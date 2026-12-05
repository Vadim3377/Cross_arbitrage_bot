# Multi-Hop DeFi Arbitrage Bot

Vadim Pankov

## Summary

AMM pools price tokens independently, so their prices drift apart. A loop of swaps that returns more
of the starting token than it spent is an arbitrage. Modelling tokens as vertices and pools as edges
weighted by −log(rate) turns every such loop into a negative cycle. The bot reads pool states at one
block, builds this graph, and searches it for short, profitable negative cycles.

## Findings

TODO

## How it works

### 1. A pool

A constant-product pool holds reserves $R_{in}, R_{out}$ of two tokens. Swapping an input $x$
(fee factor $\gamma = 1 - \text{fee}$) pays out

$$\text{out}(x) = \frac{\gamma \, x \, R_{out}}{R_{in} + \gamma \, x}$$

For a small trade the rate is $r = \gamma R_{out}/R_{in}$. For a larger trade it gets worse
(slippage). The price depends only on the pool's own reserves, so it changes only when someone
trades against that pool.

### 2. How to earn on pools

Pools do not see each other. A large trade on one pool moves its price and leaves the others
unchanged, so the same pair can be priced differently on two pools, and cross rates can become
inconsistent: going A → B → C can give a different rate from A → C directly. Buying where a token is
cheap and selling where it is dear returns more of the starting token. All hops can run in one
transaction, so there is no inventory risk. What limits profit is slippage, fees and gas.

### 3. Why a graph

Comparing each pair across exchanges finds only 2-hop opportunities. A profitable route can pass
through any sequence of pools and tokens, so the natural structure is a directed multigraph: tokens
are vertices, and each pool gives two directed edges, one per swap direction, labelled with its rate.
Pools on the same pair become parallel edges. The rate of a route is the product of its edge rates.

### 4. Arbitrage as a negative cycle

A loop is profitable when $\prod r_i > 1$. Setting each edge weight to $w = -\ln r$ gives

$$\prod_i r_i > 1 \iff \sum_i w_i < 0,$$

so a profitable loop is a **negative cycle**, a standard graph problem (Bellman-Ford detects one in
$O(VE)$). Three practical requirements go beyond plain detection and shape the rest of the design:
the cycle must pass through a token I hold, it must be short because every hop costs gas, and its
trade size must account for slippage.

### 5. What the model needs as data

For every pool: its two tokens, its reserves and its fee, all read at the **same block**, because a
loop is only real if its prices existed at the same time. That is the specification for pool
discovery.

### Pipeline

Python reads the pools and writes a snapshot. C++ searches the snapshot's graph. Python checks
results with exact on-chain maths. The snapshot is a file, so every result can be rerun without
network access.

## Pool discovery

**One block.** Every read is pinned to a single block (26,558,577), so all prices coexist.

**Every pool, not a hand-picked list.** A pool's existence is recorded only as an event in the
block that created it, so I read every creation event from each factory's deployment:
529,300 Uniswap V2 pairs and 4,845 SushiSwap pairs (both equal to the factory's own
`allPairsLength()`, so discovery is provably complete) and 74,909 Uniswap V3 pools (the V3
factory keeps no counter). This is a one-time cost: later runs read only new blocks.

**Value is not depth.** A V3 pool can hold plenty of tokens but almost nothing at its current
price, so its quoted rate only applies to dust-sized trades. Filtering by value let such pools
through and produced fake opportunities. I filter by depth instead: how much, in WETH, can be
traded before the pool's price moves 1%, computed exactly from V3 tick data. Of 30,975 pools
worth at least 0.1 WETH, 259 have at least 1 WETH of depth (63 V2, 3 SushiSwap, 193 V3).

**Tokens are identified by address, never by symbol.** A spam token also named "WETH" made an
early version start its search from the wrong token.

**Cost.** First full fetch: 63.7 min, from a partially cached state (an empty-cache time was not
measured). Refresh: 91 s, re-reading only tracked pools (value ≥ 0.1 WETH); a fresh checkout
adds a one-time index build (~85 s) and token-metadata warm-up (~45 s). A full state re-read
(`--refresh --full-state`) took ~14 min, measured before the log-index optimisation.

## Path finding

A profitable loop is a negative cycle through WETH with at most k hops. I compare three ways of
finding them. Results below are from the committed snapshot (block 26558577, 30,975 pools).

**One way to add up a cycle.** Every solver reports a cycle's weight, sum_w, by adding its edge
weights left to right from the start token, starting at 0.0. Floating-point addition is not
associative, so fixing the order means the same cycle gets the same double from every solver
and from the oracle, and the tests compare weights for exact equality. (A Bellman-Ford cycle
that misses WETH has no start token; it is summed from its own first token.)

**Exhaustive DFS (ground truth).** From WETH, extend paths one edge at a time, never reusing a
token or a pool, and record every path that returns to WETH within k hops. It is complete by
construction, but its cost grows like (branching factor)^k. A separate Python implementation
serves as a test oracle: on the committed snapshot and 200 random graphs, both return identical cycle
sets with bit-identical weights.

**Bellman-Ford / SPFA (textbook baseline).** Detects a negative cycle in O(V·E). By design it
stops at the first proof of a negative cycle and returns only the cycles its predecessor
pointers form at that moment, not all of them: with no pool filter it returned one, while the
graph has 89,538 negative cycles through WETH within 4 hops. The one it returned does not pass
through WETH. It finds *a* cycle, not one I can trade from the token I hold, which is the limitation described
by Zhang et al. [3].

**Hop-bounded DP (fast detector).** dp[h][v] is the best walk weight from WETH to v in h edges,
computed in O(k·E). It returns at most one closed walk per length, the best one, so at k = 4
with no pool filter it returned 3 (h = 2, 3, 4). One of the three revisits a token (the 2-hop
loop taken twice), so it is not a tradeable cycle: the DP optimises over walks, which may
revisit a token. It is a fast
way to ask "is there a loop?", not a way to list them.

**Depth matters more than search.** With no filter, DFS found 89,538 negative cycles out of
372,306 (k = 4). With pools filtered to at least 1 WETH of depth at 1% price impact, there were
18. The depth filter alone does this: filtering only on pool value (at least 1 WETH) still
leaves 21,403. Nearly all apparent opportunities come from pools too shallow to trade.

**Pruned DFS (main solver).** The same search as the exhaustive DFS, keeping only negative
cycles. First, one O(k·E) pass computes best_back[h][v]: the cheapest walk from v back to WETH
in at most h edges. Then, before stepping to a token, the search adds that bound (for the hops
it has left) to the weight of the path so far. If the result is above zero, no negative cycle
can lie below that token and the whole branch is skipped. The bound is safe because a minimum
over all walks is never above the weight of the simple path the DFS would take. The cut needs
the result to exceed zero by more than 1e-12, because the bound and a cycle's sum_w add the
same weights in different orders; rounding can then only cost extra search, never a missed
cycle. The table is kept only for tokens that have an outgoing edge in the filtered graph:
the snapshot lists 29,617 tokens, but a depth filter can leave a few hundred connected. The
tests require its output to equal the exhaustive DFS's negative cycles, with bit-identical
weights.

Measured on the committed snapshot: enumeration only (`--count-only`), median of 5, the pruned
time includes building the table, shown in brackets. Both find the same negative cycles in
every row.

| Filter | k | Negative cycles | Exhaustive DFS | Pruned DFS (table) | Speed-up | Nodes visited, exhaustive → pruned |
|---|---|---|---|---|---|---|
| depth ≥ 1 WETH | 2 | 0 | 0.006 ms | 0.067 ms (0.063) | 0.1× | 183 → 1 |
| depth ≥ 1 WETH | 3 | 9 | 0.025 ms | 0.077 ms (0.070) | 0.3× | 553 → 11 |
| depth ≥ 1 WETH | 4 | 18 | 0.347 ms | 0.070 ms (0.061) | 5.0× | 3,032 → 20 |
| depth ≥ 1 WETH | 5 | 26 | 1.382 ms | 0.071 ms (0.060) | 19.5× | 13,767 → 53 |
| depth ≥ 0.1 WETH | 2 | 4 | 0.018 ms | 0.120 ms (0.113) | 0.1× | 997 → 5 |
| depth ≥ 0.1 WETH | 3 | 56 | 0.092 ms | 0.167 ms (0.134) | 0.6× | 1,923 → 69 |
| depth ≥ 0.1 WETH | 4 | 326 | 1.452 ms | 0.443 ms (0.240) | 3.3× | 11,801 → 1,170 |
| depth ≥ 0.1 WETH | 5 | 2,090 | 9.366 ms | 1.042 ms (0.186) | 9.0× | 78,205 → 3,609 |
| value ≥ 1 WETH only | 2 | 95 | 0.516 ms | 0.533 ms (0.383) | 1.0× | 29,870 → 87 |
| value ≥ 1 WETH only | 3 | 1,085 | 1.345 ms | 1.809 ms (1.118) | 0.7× | 32,624 → 692 |
| value ≥ 1 WETH only | 4 | 21,403 | 14.421 ms | 5.631 ms (1.270) | 2.6× | 96,970 → 41,862 |
| value ≥ 1 WETH only | 5 | 222,785 | 143.933 ms | 41.959 ms (2.034) | 3.4× | 753,572 → 160,928 |
| no filter | 2 | 307 | 0.741 ms | 0.737 ms (0.501) | 1.0× | 30,224 → 269 |
| no filter | 3 | 3,117 | 1.839 ms | 2.273 ms (1.113) | 0.8× | 34,918 → 1,708 |
| no filter | 4 | 89,538 | 32.839 ms | 18.444 ms (1.322) | 1.8× | 193,402 → 73,959 |
| no filter | 5 | 1,390,587 | 1,310.909 ms | 274.108 ms (1.659) | 4.8× | 2,555,192 → 731,108 |

**Choosing between them (`solver auto`).** Pruning wins from k = 4 and loses below it: at
k ≤ 3 there is little left to cut, and building the table costs more than the search it saves.
Because single runs this short are noisy, I repeated k = 2, 3, 4 nine times per filter. The
exhaustive DFS was faster on median at k = 2 and k = 3 under all four filters (pruned won 0 of
9 paired runs at k = 2, and 0–5 of 9 at k = 3); the pruned DFS was faster at k = 4 under all
four (35 of 36 paired runs). Graph size, from 259 to 30,975 pools, did not move the crossover,
so the rule uses k alone: `solver auto` runs the pruned DFS when k ≥ 4 and the exhaustive DFS
otherwise, and prints which it chose and why. Both return the same cycles, so the choice
affects only speed; the tests check that auto's output equals both.

## Trade sizing

TODO

## Optimisations & benchmarks

- **Write only profitable cycles.** DFS outputs negative cycles by default (`--all` writes every
  cycle, used by the tests).
- **Flat cycle storage.** Found cycles live in three preallocated arrays (offsets, edge ids,
  weights) instead of three vectors per cycle, sized by an untimed counting pass.
- **Pruned DFS and `solver auto`** (Path finding).

### Performance as pools are added

`python -m bench.run` (or `make bench`) reproduces everything below from the committed snapshot,
except state refresh, which needs `RPC_URL`. Raw results: [bench/results.json](bench/results.json);
`python -m bench.report` prints these tables from it.

**Machine.** 13th Gen Intel Core i5-13420H (12 logical CPUs, hybrid performance/efficiency cores),
Windows 11 (10.0.26300), GCC 16.1.0 (MSYS2 UCRT64), `-O2 -std=c++17`, static linking. The laptop
was on battery, Windows "Balanced" power plan, when I checked straight after the run.

**Graphs.**
- **Real, N = 25 to 30,975 (all) pools:** the N deepest pools of snapshot 26558577. A pool's depth
  is the smaller of its two 1% depths; ties are broken by value. Each graph keeps only the tokens
  its pools use.
- **Robustness:** for each N below all, 5 seeded random sets of N pools drawn from the 2N deepest.
  Drawing from all 30,975 would give tiny graphs with almost no cycles.
- **Synthetic, 50,000 and 100,000 pools** (5 seeds each): built by token cloning
  ([bench/synthetic.py](bench/synthetic.py)). Starting from all real pools, the generator repeatedly
  picks a random real token other than WETH and adds a copy of it, wired to the same neighbours
  with the same reserves and fees. Every new pool is a real pool's parameters, and every new cycle
  has a real cycle's weight. The distributions it is meant to match:

  | | real | 50k (5 seeds) | 100k (5 seeds) |
  |---|---|---|---|
  | WETH degree | 30,223 | 48,214 – 48,611 | 96,226 – 96,909 |
  | other tokens with 1 / 2 / 3 pools | 97.30 / 1.68 / 0.54% | 97.27–97.34 / 1.40–1.53 / 0.50–0.63% | 97.28–97.36 / 1.45–1.55 / 0.49–0.54% |
  | other tokens with 4+ pools | 0.47% | 0.57 – 0.73% | 0.59 – 0.73% |
  | largest degree, other tokens | 198 | 301 – 326 | 584 – 617 |
  | edge weight p1 / p50 / p99 | −33.04 / 0.0029 / 33.05 | −33.24…−33.00 / 0.0027–0.0029 / 33.01–33.25 | −33.26…−33.10 / 0.0026–0.0029 / 33.10–33.27 |

  It does not model tokens unlike today's. The second-tier hubs (tokens other than WETH with many
  pools) grow with N, so the 4+ share and the largest degree rise.

**Timing.**
- **What is timed:** every solver at k = 3, 4 and 5, enumeration only (`--count-only`: cycles are
  counted, not stored). One untimed warm-up, then at least 5 timed runs, more while the timed total
  stays under 1 s (`--budget-ms 1000`, at most 1,000 runs).
- **Statistics:** median and p99 (nearest rank; below 100 runs, p99 is the slowest run). For
  synthetic N, the median over the 5 seeds of each seed's figure.
- **Bellman-Ford:** it does not use k, so it is run once per graph and shown under every k.
- **Stop rule:** a solver stops at the first N where its median passes 12 s. That is why
  Bellman-Ford has no 100k figure.
- **auto:** it ran the plain DFS at k = 3 and the pruned DFS at k ≥ 4, and its times match the
  solver it picked to within noise (results.json), so the tables leave it out.

![Solver runtime vs pools, k = 3](bench/runtime_k3.svg)
![Solver runtime vs pools, k = 4](bench/runtime_k4.svg)
![Solver runtime vs pools, k = 5](bench/runtime_k5.svg)

Median (p99) enumeration time:

| N | k | Plain DFS | Pruned DFS | Bellman-Ford | Hop DP | Negative cycles | Nodes, plain → pruned |
|---|---|---|---|---|---|---|---|
| 1,000 | 3 | 0.097 ms (0.196) | 0.022 ms (0.035) | 1.69 ms (5.04) | 0.009 ms (0.022) | 42 | 1,660 → 53 |
| 10,000 | 3 | 0.327 ms (0.657) | 0.401 ms (0.719) | 611 ms (622) | 0.424 ms (0.612) | 527 | 11,712 → 372 |
| 30,975 | 3 | 1.16 ms (2.24) | 1.55 ms (2.39) | 11.1 s (15.9) | 1.40 ms (2.68) | 3,117 | 34,918 → 1,708 |
| 100,000 syn. | 3 | 8.10 ms (11.99) | 6.08 ms (8.84) | not run | 3.51 ms (4.87) | 12,769 | 117,383 → 7,043 |
| 1,000 | 4 | 0.592 ms (1.13) | 0.048 ms (0.089) | 1.69 ms (5.04) | 0.024 ms (0.046) | 180 | 9,025 → 265 |
| 10,000 | 4 | 3.77 ms (4.69) | 1.38 ms (1.82) | 611 ms (622) | 0.588 ms (0.901) | 8,007 | 49,459 → 14,525 |
| 30,975 | 4 | 24.2 ms (120) | 12.0 ms (22.2) | 11.1 s (15.9) | 1.56 ms (2.42) | 89,538 | 193,402 → 73,959 |
| 50,000 syn. | 4 | 91.6 ms (116) | 37.8 ms (49.2) | 16.1 s (37.6) | 2.45 ms (3.98) | 283,391 | 577,080 → 192,107 |
| 100,000 syn. | 4 | 310 ms (337) | 127 ms (138) | not run | 4.51 ms (6.03) | 813,640 | 1,706,466 → 516,343 |
| 1,000 | 5 | 4.21 ms (9.65) | 0.173 ms (0.307) | 1.69 ms (5.04) | 0.016 ms (0.027) | 794 | 53,970 → 1,159 |
| 10,000 | 5 | 43.1 ms (52.2) | 9.78 ms (11.7) | 611 ms (622) | 0.692 ms (1.04) | 76,170 | 408,098 → 59,277 |
| 20,000 | 5 | 61.9 ms (68.1) | 16.4 ms (24.6) | 2,818 ms (2,859) | 1.55 ms (2.08) | 120,282 | 552,398 → 95,445 |
| 30,975 | 5 | 475 ms (498) | 181 ms (183) | 11.1 s (15.9) | 2.33 ms (4.01) | 1,390,587 | 2,555,192 → 731,108 |
| 50,000 syn. | 5 | 4,029 ms (4,600) | 1,230 ms (1,379) | 16.1 s (37.6) | 3.01 ms (4.13) | 6,335,015 | 11,901,588 → 3,138,201 |
| 100,000 syn. | 5 | 11.7 s (11.7) | 4,092 ms (4,148) | not run | 5.55 ms (7.89) | 22,553,555 | 44,743,593 → 11,255,225 |

Every N (25, 50, 100, 200, 500, 1k, 2k, 5k, 10k, 20k, all, 50k, 100k), and the spread over the
random subsets, is in results.json and the charts. In the charts, the bars show the range of the
5 random-subset (or seed) medians.

**Where each solver crosses the budgets** (first N whose median is over budget):

| Solver | 100 ms | 12 s (one block) |
|---|---|---|
| Bellman-Ford | 5,000 (161 ms) | 50,000 (16.1 s) |
| Plain DFS, k = 5 | 30,975 (475 ms) | not crossed at 100,000 (11.7 s) |
| Pruned DFS / auto, k = 5 | 30,975 (181 ms / 185 ms) | not crossed at 100,000 (4.1 s) |
| Plain DFS, k = 4 | 100,000 (310 ms) | not crossed |
| Pruned DFS / auto, k = 4 | 100,000 (127 ms / 129 ms) | not crossed |
| Plain, pruned, auto at k = 3; Hop DP at every k | not crossed at 100,000 | not crossed |

**What the numbers say.**
- **Search cost follows the negative cycles, not the pool count.** From 20,000 to 30,975 pools
  (+55%), k = 5 time rises 7.7× for the plain DFS and 11× for the pruned DFS. The last 11,000 pools
  are the shallowest, and they lift the negative cycles from 120,282 to 1,390,587. Ordering by depth
  means the pools a depth filter would drop are exactly the expensive ones.
- **Pruning pays most on deep, small graphs.** At k = 5 the pruned DFS was 72× faster at 200 pools
  (0.693 → 0.010 ms) and 24× at 1,000. From 20,000 pools up it was 2.6–3.8× faster. At 100,000
  synthetic pools it keeps a full k = 5 search well inside one block: 4.1 s against 11.7 s for the
  plain DFS, whose range over the 5 seeds (7.95–17.5 s) passes 12 s on some.
- **At k = 3 the faster DFS depends on the graph.** On the depth prefixes of 50 to 5,000 pools, the
  pruned DFS was faster (0.022 vs 0.097 ms at 1,000). On random subsets of the same sizes the pruned DFS
  was faster at 200 pools, the two ranges overlapped at 50–100 and 500–1,000, and the plain DFS
  was faster from 2,000. From 10,000 pools the plain
  DFS was faster on both, as `solver auto`'s rule expects. All of these differences are under
  0.1 ms. One setup difference: the Path finding measurements behind the rule kept all 29,617
  snapshot tokens in every graph, while these graphs keep only their own.
- **Bellman-Ford is the one that degrades.** Its walk-length check needs about V rounds before
  it can prove a negative cycle, so on these graphs it costs O(V·E). It passes 100 ms at 5,000
  pools and one block at 50,000, and it returns 0 to 3 cycles whatever the size.
- **Hop DP's median stays under 6 ms at every size and k.** It is a detector, not a lister
  (Path finding).
- **Random subsets agree with the prefixes in shape.** On the deeper half the random subsets
  are faster, because they hold fewer of the deepest, best-connected pools: at k = 5 and 20,000
  pools, plain DFS takes 46–60 ms against 61.9 ms for the prefix. Below 1,000 pools medians are a
  few microseconds, and timer noise sets the spread.

**Note on the Path finding table.** It gives 1,311 ms for the plain DFS at k = 5 with no filter.
The same command (`solver dfs --count-only --k 5 --min-weth 0 --min-depth 0` on the committed
snapshot) now takes 491–524 ms over 6 repeats. The node counts are identical. The earlier power
state was not recorded, so the cause is unknown. On this hybrid laptop CPU, compare timings only
within one run.

### State refresh

Time to re-read the state of the N deepest pools at a fresh block. For each run: one
`eth_blockNumber`, then Multicall3 batches of 500 calls sent one after another (`getReserves` per
V2 pool; `slot0` and `liquidity` per V3 pool), then decoding into reserves. Tick data is not
re-read, because it feeds only the depth estimate. Endpoint: `https://ethereum-rpc.publicnode.com`
(public, free). Median of 3 runs, no call failed.

![State refresh vs pools](bench/state_refresh.svg)

| N | Median | Min – max | Calls | RPC requests |
|---|---|---|---|---|
| 25 | 0.21 s | 0.19 – 0.61 s | 49 | 2 |
| 100 | 0.21 s | 0.20 – 0.23 s | 180 | 2 |
| 1,000 | 0.69 s | 0.69 – 0.79 s | 1,439 | 4 |
| 2,000 | 1.35 s | 1.34 – 1.53 s | 2,611 | 7 |
| 5,000 | 3.41 s | 2.94 – 3.41 s | 5,911 | 13 |
| 10,000 | 6.86 s | 6.37 – 6.92 s | 11,190 | 24 |
| 20,000 | 14.46 s | 13.85 – 15.22 s | 21,360 | 44 |
| 30,975 | 23.75 s | 21.57 – 25.04 s | 32,892 | 67 |

On this endpoint, refreshing the state takes far longer than the search. At 20,000 pools, a
refresh takes 14.5 s, more than one block, while the pruned DFS at k = 5 takes 16 ms. Each
request costs about 0.33–0.35 s at the larger N, so refresh time grows linearly with the number of
requests. Past a few thousand
pools, a bot needs parallel requests, a faster node, or event-driven updates (`Sync` / `Swap` logs)
rather than re-reading everything.

## Assumptions

- All pools are read at the same block.
- A V3 pool is modelled as a constant-product pool with virtual reserves, valid only while a trade stays within its current price range.
- Pools worth less than 1 WETH are excluded.

## Language choice

Put the fast language where the time goes. Fetching is I/O-bound (about 80% of its time is RPC
wait), so Python is fine there, and its arbitrary-precision integers reproduce on-chain maths
exactly. Graph search is CPU-bound and is what gets benchmarked, so it is
in C++17.

## How to reproduce

All results reproduce from the committed snapshot (`data/snapshot_26558577.json` and its
`.meta.json`) without any RPC access: build the solver and run it, or run `pytest`. Fetching is
only needed for a new snapshot.

Requirements: Python 3.11+, a C++17 compiler (GCC or Clang), CMake 3.16+ and Ninja
(`pip install cmake ninja` works).

With `make`:

```bash
make setup                                            # .venv + requirements
cp .env.example .env                                  # set RPC_URL and LOGS_RPC_URL
make fetch                                            # writes data/snapshot_<block>.json
make build
make test
./solver/build/solver data/snapshot_<block>.json
```

Or the same steps by hand:

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # set RPC_URL and LOGS_RPC_URL
python -m fetcher.discover                            # full discovery, writes data/snapshot_<block>.json
python -m fetcher.discover --refresh                  # later runs: new logs + tracked pools' state
python -m fetcher.discover --refresh --full-state     # same, but re-read every known pool
cmake -S solver -B solver/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build solver/build
./solver/build/solver data/snapshot_<block>.json
pytest
```

Linting (optional): `pip install -r requirements-dev.txt` adds pyflakes; run
`python -m pyflakes fetcher oracle tests bench`.

**Fetch times (measured).** Full discovery reads every pool-creation event since each factory was
deployed. `eth_getLogs` goes to `LOGS_RPC_URL` (Infura; this plan allows at most 10,000 blocks per
request), everything else to `RPC_URL`. The creation logs are cached in `data/cache/`, which is not
committed, so a later run only fetches blocks added since.

| Run | Time | Of which getLogs |
|---|---|---|
| Full fetch | 3,822 s (63.7 min) | 2,684 s prefetch + 66 s catch-up; 3,625 requests |
| `--refresh --full-state` (all 609,054 pools) | 860 s (14.3 min) | 3 requests, 0.4 s |
| `--refresh` (30,975 tracked pools, token cache filled) | 91 s | 3 requests, 0.4 s |

The full-fetch time started from a partly filled cache: Uniswap V2 logs up to block 22,428,942 were
already cached by earlier interrupted runs; SushiSwap and Uniswap V3 were fetched from their
deployment blocks. That run also predates a valuation fix that shrank the tick-data stage from
216 s to 32 s, so a full fetch today would be about 3 minutes shorter. The `--full-state` row was
measured before `--refresh` tracked pools, when it read every pool's state; that is what
`--full-state` does now.

A plain `--refresh` re-reads state only for tracked pools: those in the latest snapshot in `data/`
(worth at least 0.1 WETH) plus every pool created since that snapshot's block. State changes every
block, so these are re-read every run. Token symbols and decimals do not change, so they are cached
in `data/cache/tokens.json` and only new tokens are read; the first run that fills this cache spent
46 s on them, later runs under 1 s. The measured 91 s split into: V2 state 27 s, V3 state 11 s, V3
tick data 35 s, 8 s to load the creation-log index, 4 s to catch up the logs, and 0.6 s of token
metadata. RPC wait was 64% of it.

Use `--full-state` from time to time, and before publishing a snapshot: a pool that was empty at the
last full read can be refilled later, and only a full state read notices it. It also re-reads all
token metadata.

## Reviewer quick start

**Level 1: no RPC, the committed snapshot.** Everything in the write-up can be checked this way.
It needs Python 3.11+, a C++17 compiler, CMake and Ninja; `pip` and the first CMake configure
download packages (nlohmann/json for the solver), but nothing talks to a blockchain node.

```bash
python -m venv .venv
source .venv/bin/activate                      # Windows (Git Bash): source .venv/Scripts/activate
pip install -r requirements-dev.txt
cmake -S solver -B solver/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build solver/build
pytest
./solver/build/solver data/snapshot_26558577.json
./solver/build/solver dfs --snapshot data/snapshot_26558577.json --k 3 --min-weth 1 --min-depth 1
python -m oracle.brute --snapshot data/snapshot_26558577.json --k 3 --min-weth 1 --min-depth 1
```

`pytest` includes the differential tests (C++ against the Python oracle on the committed snapshot
and 200 random graphs). The two `dfs`/`oracle` commands print the same cycle counts.

**Level 2: a fresh snapshot.** Needs `RPC_URL` (any mainnet node, recent state only) and
`LOGS_RPC_URL` (one that serves `eth_getLogs` back to block 10,000,835, e.g. Infura) in `.env`.

```bash
cp .env.example .env                           # fill in RPC_URL and LOGS_RPC_URL
python -m fetcher.discover                     # first fetch: builds data/cache/, writes a snapshot
python -m fetcher.discover --refresh           # every later update
```

Measured: the first fetch took 3,822 s (63.7 min), **partially cached**: Uniswap V2 logs up to
block 22,428,942 were already in the cache. From an empty cache it takes longer (not measured).
A `--refresh` afterwards took 91 s.

## References

1. Multicall3: github.com/mds1/multicall
2. Uniswap Labs. "A Primer on Uniswap v3 Math." 2023.
3. Zhang, Y., Yan, T., Lin, J., Kraner, B., Tessone, C. J. "An Improved Algorithm to Identify More
   Arbitrage Opportunities on Decentralized Exchanges." arXiv:2406.16573, 2024.
