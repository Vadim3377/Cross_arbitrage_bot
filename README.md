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
  cycle, used by the tests). Output time at k = 4 with no filter: 913 ms → 166 ms
  (19,189 cycles written instead of 98,520).
- **Flat cycle storage.** Found cycles live in three preallocated arrays (offsets, edge ids,
  weights) instead of three vectors per cycle. Measured on the development snapshot at k = 4,
  storing every cycle, same build flags; each figure is the median of 11 runs, each run itself
  the median of 5:

  | Filter | Cycles | Enumeration, old → new | Enumeration + sort, old → new |
  |---|---|---|---|
  | 1 WETH value and depth | 3,374 | 3.68 → 0.09 ms | 4.58 → 0.60 ms |
  | none | 98,520 | 71.3 → 5.5 ms | 98.5 → 27.2 ms |

  The new figures leave out an untimed counting pass that sizes the arrays (0.07 ms and 5.2 ms).
  Including it, new enumeration takes 0.16 ms and 10.6 ms.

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
`python -m pyflakes fetcher oracle tests`.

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
