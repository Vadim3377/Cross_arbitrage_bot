# Multi-Hop DeFi Arbitrage Bot

Vadim Pankov

## Summary

AMM pools price tokens independently, so their prices drift apart. A loop of swaps that returns more
of the starting token than it spent is an arbitrage. Modelling tokens as vertices and pools as edges
weighted by −log(rate) turns every such loop into a negative cycle. The bot reads pool states at one
block, builds this graph, and searches it for short, profitable negative cycles.

## Findings

Snapshot block 26,558,577 (2026-12-04 18:26:59 UTC): 30,975 pools. Cycles start at WETH and have
k ≤ 5 hops. Two filters apply by default:
- the staleness filter drops pools whose state last changed more than 30 days before the block
  (Staleness filter);
- gas is charged at the cost **measured by simulated execution** at this block (Simulated
  execution), at a gas price of 2.30 gwei (the header's base fee plus the assumed tip).

Data: `data/findings_26558577.json`. Reproduce with `make findings`.

**Funnel.**

| Depth filter (WETH) | Negative cycles | Profitable at x* | Profitable after gas | After gas, model valid | Profitable after gas, sized by simulation |
|---|---|---|---|---|---|
| ≥ 1 | 26 | 26 | **0** | 0 | **0** of 1 candidate |
| ≥ 0.1 | 1,065 | 1,065 | **0** | 0 | not run |
| ≥ 0.1, staleness filter off | 2,090 | 2,090 | 587 | 162 | not run |
| ≥ 1, fresh block 26,564,177 | 4,518 | 4,518 | 886 | 127 | **50 of 50** sized (cap 50; 2,573 candidates) |

The last column comes from Simulation-based sizing (Trade sizing). Its candidates are the
depth ≥ 1 loops that are profitable after gas in the model or flagged `exceeds_range`. The 50 with
the highest model net profit are sized; the rest are not.

- **Depth ≥ 1:** all 26 cycles have V3 hops, and one exceeds its tick range at x*. All 26 were
  executed in simulation (Simulated execution), and each loses 0.00065 to 0.0013 WETH after gas.
  - The best is WETH → DAI → USDC → WETH, through Uniswap V3 pools with fees of 5, 1 and 1 bps.
  - It has x* = 0.1152 WETH and a simulated gross profit of 0.0000455 WETH, against 301,309 gas
    (0.00069 WETH).
  - At real fees, this snapshot holds no loop that pays for its gas. None of the 26 involves a
    stale pool.
- **Depth ≥ 0.1:** the staleness filter removes all 587 after-gas survivors, and every one of them
  passes through one token (next paragraph).

**On-chain state is not tradable liquidity.** With the staleness filter off, every loop that
survives gas at depth ≥ 0.1 passes through the token
[`USD`](https://etherscan.io/token/0xd233D1f6FD11640081aBB8db125f722b5dc729dc) (on-chain
`name()` "Dollars", 9 decimals). Its two main pools price it 4.2× apart:
- the Uniswap V2 WETH/USD pair
  [`0x582E3DA3…B2ac`](https://etherscan.io/address/0x582E3DA39948C6339433008703211aD2c13EB2ac),
  which holds 1,938.7 WETH: 1 USD = 0.002854 WETH, or 4.43 DAI at the deepest WETH/DAI pool;
- the DAI/USD pair
  [`0x1d1126cc…1f16`](https://etherscan.io/address/0x1d1126cc2C77384448913b41fbf308563AaE1f16):
  1 USD = 1.066 DAI.

So the model reports about 22.9 WETH of profit on a 22.2 WETH trade. Three measurements explain
it:
- **The DAI/USD pair is frozen.** Its `getReserves().blockTimestampLast`, read at the snapshot
  block, is 2020-09-20 15:16:09 UTC: its reserves have not changed for 2,266 days.
- **The WETH/USD pair's fresh timestamp is not trading.** Its `blockTimestampLast` is 2026-04-06
  05:49:47 UTC (block 24,818,646). The logs of that block show what set it: transaction
  [`0xe6dba06f…a9e7`](https://etherscan.io/tx/0xe6dba06f5ea8bbf30bb3f3ba1048f2687742f3bcfdcd9efb84f8af452f9ba9e7)
  flash-swapped 1,295,536,723,033 wei of WETH out of the pair and repaid 1,299,435,028,118 wei in
  the same call. The pair's USD reserve was 679,288,231,504,582 both before and after. A
  one-token flash loan refreshes the timestamp without anyone trading USD.
- **USD transfers revert in simulation.** All 10 of the most profitable USD loops were executed
  with `eth_call`. Each reverts at the hop that should pay USD out of the DAI/USD pair, with
  `UniswapV2: TRANSFER_FAILED`: the pair's USD transfer fails. This happens at block 26,558,577
  and again at block 26,564,177.

The pools' reserves are a record of past state, not liquidity. A price gap this large could not
last in a competitive market unless trading were impossible, and simulation shows that it is.
This repository now guards against it in two ways:
- the staleness filter, which drops both pairs (242.5 and 2,266 days old), so they never reach
  the funnel;
- simulated execution, which shows the loops revert.

The WETH/USD pair is also a counterexample to relying on the filter alone. Its timestamp was
refreshed by flash loans, so at a block within 30 days of such a loan the filter would keep it.
Simulation would still catch it.

**A volatile block (fresh run, block 26,564,177, 2026-12-05 13:08:59 UTC).**
`python -m validate --fresh` fetched a new snapshot (30,947 pools) and solved, sized and simulated
it in one run, 18 hours after the main snapshot. The base fee was 65.6 gwei, against 2.07 gwei
at the main snapshot, and the market was out of line:
- there were 4,518 negative cycles at depth ≥ 1 (staleness filter on), against 26;
- 672 of them were profitable after simulated gas in execution, 141 of those with a valid model;
- the best was WETH → cirBTC → USDC → USDT → WBTC → WETH, five Uniswap V3 hops. Its input was
  25.32 WETH, its simulated gross profit 0.378952 WETH (the model predicted 0.378954), and its
  net profit +0.343 WETH after 541,668 gas.

These counts are loops, not independent opportunities: the profitable loops share pools (the
WBTC/USDT V3 pool is in 213 of them), and executing one changes the others. The state is the
state at the end of that block, so a real trade would have to be first in the next block, against
every other searcher. Competition is not modelled.

That snapshot is committed, gzipped: `data/snapshot_26564177.json.gz` (4,992,073 bytes; 17,726,114
uncompressed), with `data/gas_simulated_26564177.json`. `make findings-fresh` rebuilds
`data/findings_26564177.json` from the repository alone. It gives the same funnel as the run above:
4,518 / 4,518 / 886 / 127 at depth ≥ 1 and 37,306 / 37,306 / 3,777 / 183 at depth ≥ 0.1. Its top
loop is the same cirBTC loop, with x* = 25.324 WETH and a model net profit of 0.3416 WETH.
Simulation needs RPC.

**Opportunity lifetime** (`python -m validate.lifetime`, `data/lifetime_26564177.json`; 60 Infura
requests: 40 `eth_call`, 11 `eth_getBlockByNumber`, 1 `eth_getLogs`, 8 `eth_getTransactionByHash`).
The 20 loops with the highest simulated net profit at block N = 26,564,177 were re-simulated at
the same input at N+1, …, N+10, stopping at the first block where the call reverts or the net
profit is ≤ 0. Net profit at block B is charged at that block's base fee plus the same tip.
- At N, Infura reproduced the fresh run's publicnode simulation to the wei for all 20 loops.
- **All 20 vanished at N+1.** None reverted. Their net profit went from +0.155 … +0.343 WETH to
  −0.233 … −0.930 WETH (inputs 14.4 to 29.6 WETH). The gross output fell by 0.409 to 1.245 WETH.
  The base fee rose only 1.4% (65.59 to 66.50 gwei), so the loops' pools changed, not the gas.
- **What changed:** block N+1 has 45 transactions with Swap events on the loops' 21 pools, 3 to 29
  per loop. On 18 loops, the first of them is among the block's first 7 transactions (index 0, 4
  or 6).
- **Transactions that swapped on several of a loop's pools:** 8 such transactions, in 19 of the 20
  loops. Seven come from one sender, `0x832bc12f…865A`, through contract `0xaD213Ae0…3221`, at
  transaction indices 10 to 83. One of them, `0x5db21917…978f`, swapped on 3 of the 5 pools of
  WETH → PAXG → XAUt → USDT → WBTC → WETH. The eighth, `0xe60504aa…9fda` (index 102, contract
  `0xA3FEAe84…a865`), swapped on 2 pools of each of 13 loops. A transaction that swaps through
  several pools of one loop is the pattern of a competing arbitrage. Its calldata was not decoded,
  so this is likely, not proven.

| # | Loop (k) | Input (WETH) | Net at N | Net at N+1 | Lifetime | Swap txs on its pools in N+1 | of which on ≥ 2 of its pools |
|---|---|---|---|---|---|---|---|
| 1 | WETH → cirBTC → USDC → USDT → WBTC → WETH (5) | 25.32 | +0.3433 | −0.8930 | 1 block | 17 | 1 |
| 5 | WETH → cirBTC → USDC → USDT → WETH (4) | 21.88 | +0.2319 | −0.4342 | 1 block | 16 | 1 |
| 6 | WETH → cirBTC → USDC → DAI → USDT → WETH (5) | 21.40 | +0.2172 | −0.4300 | 1 block | 9 | 1 |
| 11 | WETH → cirBTC → USDC → WBTC → WETH (4) | 19.20 | +0.1739 | −0.2334 | 1 block | 6 | 1 |
| 12 | WETH → PAXG → USDC → USDT → WBTC → WETH (5) | 19.10 | +0.1699 | −0.6611 | 1 block | 19 | 1 |
| 13 | WETH → XAUt → USDT → WBTC → WETH (4) | 15.02 | +0.1682 | −0.6914 | 1 block | 12 | 1 |
| 14 | WETH → USDT → WBTC → WETH (3) | 26.38 | +0.1646 | −0.8050 | 1 block | 15 | 0 |
| 15 | WETH → PAXG → XAUt → USDT → WBTC → WETH (5) | 15.87 | +0.1618 | −0.5641 | 1 block | 14 | 3 |
| 20 | WETH → USDC → USDT → WBTC → WETH (4) | 29.56 | +0.1548 | −0.8215 | 1 block | 29 | 3 |

The table shows the best-ranked loop of each token path; all 20 rows, with transaction hashes,
are in the JSON file. Lifetime = V − N, where V is the first block at which the loop no longer pays.
Here every opportunity existed only in the state of block N: a trade had to be in block N+1, ahead
of these transactions. The input stayed at the N-optimal size; whether a smaller trade still paid
at N+1 was not tested.

**Fee sensitivity.** Every pool's fee was scaled to 100, 75, 50, 25 and 0% of its real value, and
the funnel was rerun at each level, with the staleness filter on and simulated gas. Only the model
profit was computed here. The negative cycles come from the Python oracle, because the solver reads
fees as integer bps; at 100% the oracle's cycles are checked to be identical to the solver's.

| Fee level | Depth ≥ 1: negative / after gas / model valid | Depth ≥ 0.1: negative / after gas / model valid |
|---|---|---|
| 100% | 26 / 0 / 0 | 1,065 / 0 / 0 |
| 75% | 197 / 0 / 0 | 3,012 / 0 / 0 |
| 50% | 929 / 4 / 2 | 9,675 / 16 / 13 |
| 25% | 4,159 / 123 / 106 | 26,755 / 252 / 226 |
| 0% | 11,068 / 2,165 / 1,598 | 58,615 / 3,429 / 2,614 |

![Fee sensitivity, depth ≥ 1](sizing/fee_sensitivity_depth_1.svg)
![Fee sensitivity, depth ≥ 0.1](sizing/fee_sensitivity_depth_0.1.svg)

Fees are what keep the pools consistent. At depth ≥ 1, halving every fee gives 4 loops that pay
for gas, and removing fees gives 2,165. With stale pools removed, depth ≥ 0.1 behaves the same way:
nothing survives gas at 75% of real fees or above.

**Injected-mispricing test** (`tests/test_sizing.py`, automated). The test copies the snapshot and
makes WBTC 2% cheaper in the deepest V2 WETH pair, Uniswap V2 WBTC/WETH `0xBb2b8038…D940`, which is
8.86 WETH deep. It does this by multiplying the pool's WBTC reserve by 1.02, and then reruns the
solver and the funnel.

Before the injection, the loop WETH → WBTC (Uniswap V2) → WETH (SushiSwap `0xCEfF5175…3a58`) is
absent. After it, there are 712 negative cycles at depth ≥ 1, up from 26, and 686 of them pass
through the moved pool. The test checks the two-pool loop against a closed-form hand calculation.
That calculation uses 80-digit decimals and does not use `sizing/compose.py`:

| | Bot (V2-exact, integer) | Hand calculation |
|---|---|---|
| x* (WETH) | 2.748304074732513559 | 2.7483040747325135615 |
| Gross profit (WETH) | 0.019063589009536834 | 0.0190638403850551085 |
| Net profit after 216,448 gas, receipt estimate (WETH) | 0.018565132609020738 | |

The test asserts two things:
- x* matches within 3 wei (the measured difference is under 1 wei);
- the integer profit is below the real-valued profit by at most the rounding bound. That bound is
  one WBTC satoshi valued at the exit pool's price, plus 2 wei. The measured gap is 2.5·10⁻⁷ WETH.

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
every row. Laptop plugged in, energy saver off, Windows power mode "Best performance"
(conditions and machine under Optimisations & benchmarks; `python -m bench.run --path-finding-only`
reproduces this table and the crossover runs below). The table predates the staleness filter and
counts every pool that passes the value and depth filters; the benchmark runs with
`--max-stale-days off`, and the solver's default (30 days) gives fewer pools and cycles.

| Filter | k | Negative cycles | Exhaustive DFS | Pruned DFS (table) | Speed-up | Nodes visited, exhaustive → pruned |
|---|---|---|---|---|---|---|
| depth ≥ 1 WETH | 2 | 0 | 0.003 ms | 0.030 ms (0.029) | 0.1× | 183 → 1 |
| depth ≥ 1 WETH | 3 | 9 | 0.015 ms | 0.028 ms (0.025) | 0.5× | 553 → 11 |
| depth ≥ 1 WETH | 4 | 18 | 0.086 ms | 0.035 ms (0.030) | 2.5× | 3,032 → 20 |
| depth ≥ 1 WETH | 5 | 26 | 0.420 ms | 0.038 ms (0.031) | 11.1× | 13,767 → 53 |
| depth ≥ 0.1 WETH | 2 | 4 | 0.010 ms | 0.043 ms (0.039) | 0.2× | 997 → 5 |
| depth ≥ 0.1 WETH | 3 | 56 | 0.051 ms | 0.060 ms (0.049) | 0.8× | 1,923 → 69 |
| depth ≥ 0.1 WETH | 4 | 326 | 0.450 ms | 0.088 ms (0.046) | 5.1× | 11,801 → 1,170 |
| depth ≥ 0.1 WETH | 5 | 2,090 | 3.402 ms | 0.271 ms (0.050) | 12.5× | 78,205 → 3,609 |
| value ≥ 1 WETH only | 2 | 95 | 0.153 ms | 0.273 ms (0.190) | 0.6× | 29,870 → 87 |
| value ≥ 1 WETH only | 3 | 1,085 | 0.935 ms | 0.829 ms (0.452) | 1.1× | 32,624 → 692 |
| value ≥ 1 WETH only | 4 | 21,403 | 4.192 ms | 1.983 ms (0.519) | 2.1× | 96,970 → 41,862 |
| value ≥ 1 WETH only | 5 | 222,785 | 53.412 ms | 16.075 ms (0.706) | 3.3× | 753,572 → 160,928 |
| no filter | 2 | 307 | 0.168 ms | 0.294 ms (0.205) | 0.6× | 30,224 → 269 |
| no filter | 3 | 3,117 | 0.691 ms | 1.009 ms (0.542) | 0.7× | 34,918 → 1,708 |
| no filter | 4 | 89,538 | 13.165 ms | 6.301 ms (0.558) | 2.1× | 193,402 → 73,959 |
| no filter | 5 | 1,390,587 | 244.477 ms | 99.259 ms (0.707) | 2.5× | 2,555,192 → 731,108 |

**Choosing between them (`solver auto`).** Pruning wins from k = 4 and loses below it: at
k ≤ 3 there is little left to cut, and building the table costs more than the search it saves.
Because single runs this short are noisy, I repeated k = 2, 3, 4 nine times per filter (paired
runs, each a median of 5). At k = 2 the exhaustive DFS was faster under all four filters (pruned
won 0 of 36 paired runs). At k = 3 it was faster on median under three filters and tied under
depth ≥ 0.1 WETH (0.051 ms each; pruned won 4 of 9 there and 0 of 9 under the other three). The single table run under
value ≥ 1 WETH at k = 3 put the pruned DFS ahead (0.829 vs 0.935 ms); the nine paired runs put
the exhaustive DFS ahead (medians 0.365 vs 0.714 ms), so that row is noise. At
k = 4 the pruned DFS was faster under all four (36 of 36). So `solver auto` runs the pruned DFS
when k ≥ 4 and the exhaustive DFS otherwise, and prints which it chose and why. Both return the
same cycles, so the choice affects only speed; the tests check that auto's output equals both.
On small graphs at k = 3 the faster solver varies (Optimisations & benchmarks: on graphs of up
to 5,000 pools each wins on some), but all those differences are under 0.1 ms, so auto keeps its
k-only rule.

## Trade sizing

Code: `sizing/` (compose.py, exact_v2.py, v3range.py, gas.py, funnel.py). Every cycle the solver
finds is sized separately. The DFS cycles have at most 5 hops and start at WETH, and the search runs
at depth ≥ 1 and at depth ≥ 0.1 WETH.

**Composition.** One constant-product hop with reserves R_in, R_out and fee f (in pips, 10⁶ =
100%) maps the amount in x to

    out(x) = A·x / (B + C·x),   A = (10⁶ − f)·R_out,   B = 10⁶·R_in,   C = 10⁶ − f

This is a Möbius map, and putting one such map into another gives a map of the same form. If the
first hop is (A, B, C) and the next is (a, b, c), the pair is

    A' = a·A,   B' = b·B,   C' = b·C + c·A

So a cycle of any length collapses to a single F(x) = A·x / (B + C·x), using exact integers. The
profit is P(x) = F(x) − x. Setting P'(x) = A·B / (B + C·x)² − 1 = 0 gives

    x* = (√(A·B) − B) / C,   P(x*) = (√A − √B)² / C

The profit is positive only if A > B, that is F'(0) = A/B > 1: the marginal rate around the loop
is above 1. This is the same condition as a negative cycle (Σ −log rate < 0), so every negative
cycle has a positive model profit at x*. The "profitable at x*" stage below therefore always equals
the negative-cycle count. Only integer rounding could make the two differ, and on this snapshot it
did not. The full derivation is the docstring of `sizing/compose.py`. x* is taken as
floor(x*), with an integer square root.

**Exact check, V2-style cycles.** If every hop is Uniswap V2 or SushiSwap, the profit is
recomputed with the on-chain integer `getAmountOut` (997/1000, rounding down at each hop) at
floor(x*) and its 2 neighbours on each side. The best integer input and its profit in wei are
reported, with method `v2_exact`.

**V3 hops.** A V3 hop uses its virtual reserves in the same formula and is flagged `v3_approx`.
This is exact only while the trade stays inside the current initialized-tick range. Using the stored
tick data, each V3 hop is checked at the amount that reaches it when x* enters the cycle. The check
computes the price after the trade and compares it with the nearest initialized tick in the
direction of the trade. The hop is then marked with one of these statuses:
- `within_range`;
- `exceeds_range`: the trade crosses the tick, so the model profit does not hold;
- `beyond_tick_data`: there is no initialized tick on that side within the fetched range, and the
  trade leaves that range;
- `no_tick_data`.

**Simulation-based sizing** (`python -m validate.simsize --block B`, `data/simsize_<block>.json`).
For V3 hops, exact sizing would mean porting Uniswap V3's swap maths: tick crossings, liquidity
changes, rounding. This project does not port it. It measures the profit function itself instead:
the objective is the net profit of an `eth_call` simulation (Simulated execution),
final WETH − input − transaction gas × gas price. That is exact by construction: it runs the
pools' own code at the pinned block, so it includes tick crossings, real token transfers and the
gas actually used. Production searchers also size against simulated or locally executed state
rather than a closed-form model.
- **Search:** golden-section search on [0, 2·x*], over integer wei. Profit is concave in the input,
  because it is a composition of concave increasing swap functions minus the input. Gas steps
  slightly when a tick is crossed. The model x* is simulated first. The search stops when the
  bracket is narrower than 10⁻⁴ × the best input, or after 30 simulations. A reverting call counts
  as −∞.
- **Candidates:** the depth ≥ 1 funnel (k ≤ 5, staleness filter on, simulated gas). A loop is a
  candidate if it is profitable after gas in the model or flagged `exceeds_range`. They are ordered
  by model net profit, and the first 50 per block are sized, to bound RPC use. Depth ≥ 0.1 was not
  used: 3,594 of its 3,777 after-gas loops at the fresh block rest on a model flagged not valid
  (2,762 have `no_tick_data`).
- **Cost:** about 24 simulations per loop (24 or 25 here; all 51 searches converged), one
  `eth_call` each. That is 28 Infura requests at block 26,558,577 (6.5 s) and 1,214 at block
  26,564,177 (1,213 `eth_call` + 1 `eth_getStorageAt`, 212 s).

| | Block 26,558,577 | Block 26,564,177 |
|---|---|---|
| Candidates (model after gas / flagged `exceeds_range`) | 1 (0 / 1) | 2,573 (886 / 2,446) |
| Sized | 1 | 50: all profitable after gas in the model, 40 of them flagged `exceeds_range` |
| Profitable after gas, sized by simulation | 0 | 50 |
| `exceeds_range` loops sized: profitable / unprofitable | 0 / 1 | 40 / 0 |

- **Block 26,558,577.** The only candidate is WETH → DAI → USDC → USD1 → USDT → WETH
  (`exceeds_range`). Its model x* is 0.0393 WETH with a model net profit of −0.00122 WETH. At x*
  the simulation gives −0.00129 WETH; the best simulated input, 0.0196 WETH, gives −0.00127 WETH.
  Gas dominates either way.
- **Block 26,564,177, model-valid loops (10).** The simulated optimum is within 0.94% of the model
  x* and pays 0.0009 to 0.0021 WETH more than the model predicts.
- **Block 26,564,177, `exceeds_range` loops (40).** The best input is up to 32% below the model
  x*: the model overstates the depth beyond the crossed tick. Sizing by simulation raised net
  profit above the simulation at x* by up to 0.258 WETH, 0.671 WETH in total over the 50 loops.
  The largest case is WETH → cirBTC → USDC → USDT → WBTC → WETH: at its model x* (15.51 WETH) it
  loses 0.076 WETH; at 13.20 WETH it earns +0.182 WETH. It is the one loop that sizing by simulation
  turned from unprofitable at x* into profitable.
- **What the cap leaves out.** Ranking by model net put only loops that were already profitable
  after gas in the model into the top 50. The 1,687 candidates flagged `exceeds_range` whose model
  net is ≤ 0 were not sized at the fresh block. Whether any of them pays was not measured.

**Gas, receipt estimate** (`python -m sizing.run --measure-gas`, saved to
`data/gas_26558577.json`). This was the Phase 4 estimate. Since Phase 5 the funnel charges the gas
measured by simulated execution instead (Simulated execution, which compares the two), and the
receipt estimate is kept for comparison. The gas price has two parts, used for both:
- the snapshot block's `baseFeePerGas`, read from its header: 2.067 gwei;
- a priority fee of 0.236 gwei. This is an **assumption**: it equals the median tip paid by the
  sampled swaps.

The gas per hop comes from receipts of real transactions in the 50 blocks up to the snapshot block.
A transaction was used only if it emitted exactly one `Swap` event, from a pool in the snapshot,
and its other logs were only Transfer, Approval, Sync, Deposit or Withdrawal events. Twenty such
transactions were taken per pool type, and their hashes are in the gas file.

| Pool type | Median gasUsed | Per hop (− 21,000) |
|---|---|---|
| V2-style (Uniswap V2, SushiSwap) | 118,724 | 97,724 |
| Uniswap V3 | 134,975.5 | 113,975.5 |

The gas for a cycle is 21,000 + the sum of its hops. Examples:
- a two-hop V2 loop: 216,448 gas, 0.000498 WETH;
- a three-hop V3 loop: 362,926.5 gas, 0.000836 WETH.

**Assumptions.** These are listed in `sizing/run.py` (ASSUMPTIONS) and written into the findings
file:
- V3 hops use virtual reserves (`v3_approx`), and each V3 hop's tick range is checked as described
  above;
- V2-style hops are exact integer maths, at a 0.3% fee;
- the gas price is the base fee plus the median sampled tip;
- gas is a cost per hop type plus a fixed overhead per loop: the medians measured by simulated
  execution (the receipt estimate, median of 20 samples minus 21,000, is kept for comparison);
- x* is held in WETH, so no flash-loan fee is paid;
- the funnel's profit assumes tokens transfer like plain ERC-20s. Simulated execution checks this
  for the loops it runs: a transfer tax shows up as a smaller output, and a pause or blocklist as a
  revert;
- there is no competition, so the cycle executes against the snapshot state;
- pools older than `--max-stale-days` (30) at the snapshot block are left out (Staleness filter);
- fee sensitivity keeps the stored depths and the same gas.

## Staleness filter

Code: `fetcher/staleness.py`; the filter itself is in `solver/src/graph.cpp`, `oracle/brute.py` and
`sizing/`. Every pool in a snapshot carries `last_update_ts`, and the header carries
`block_timestamp`:
- **V2 / SushiSwap:** `getReserves().blockTimestampLast`, the block time of the pair's last swap,
  mint, burn or `sync()`. It comes from the call the fetcher already makes.
- **Uniswap V3:** `observations(slot0.observationIndex).blockTimestamp`, one extra call per pool.
  The pool writes an observation on the first tick-moving swap of a block, or when in-range
  liquidity changes. A V3 pool whose swaps all stay inside one tick therefore looks older than
  its last swap.

The solver, the oracle, `sizing.run` and `validate` take `--max-stale-days` (default 30; `off`
disables it). They drop pools older than that at the snapshot block and print how many they
dropped. A snapshot without timestamps is not filtered. The committed snapshot was given its
timestamps afterwards, read at its own block 26,558,577 (`python -m fetcher.staleness --endpoint
logs`, 68 requests to Infura, 55 s). Every reserve and sqrtPrice read back matched the snapshot.
At that block:
- 14,536 of the 30,975 pools (47%) had not changed for more than 30 days (14,035 of 29,058 V2,
  501 of 1,917 V3);
- the median age was 28.4 days.

**Limitation: a fresh timestamp does not prove a pool is tradable.** `sync()`, a donation, or a
flash swap that borrows and repays one token updates `blockTimestampLast` without the other token
moving. The WETH/USD pair in Findings is a real case. The filter removes pools nobody has touched;
it is a first filter, not proof. Simulated execution is the check.

The Path finding table and the benchmarks were measured on every pool that passes the value and
depth filters. `bench.pathfinding` passes `--max-stale-days off`, and bench subsets carry no
timestamps, so those numbers reproduce unchanged.

## Simulated execution

Code: `simulate/` (the executor and its driver) and `validate/` (the pipeline). A cycle is
executed with one `eth_call` at the snapshot block. Nothing is deployed or sent.

**Executor** (`simulate/CycleExecutor.sol`, compiled with solc 0.8.28 through py-solc-x; the
bytecode is committed as `simulate/CycleExecutor.json` and checked against the source's hash). It
runs the hops in order:
- **V2 hop:** transfer the input to the pair, compute `getAmountOut` from what the pair actually
  received, and call `pair.swap`.
- **V3 hop:** call `pool.swap` exact-input with TickMath's extreme price limit, and pay in
  `uniswapV3SwapCallback`, which only the active pool may call (guarded with transient storage).
- **Outputs:** each hop's output is the executor's balance change, so a transfer fee shows up as
  a smaller output.
- **Return values:** the final WETH balance, each hop's output, and gas measured inside the
  contract (`gasleft()` before and after each hop and around the whole loop).
- **Failures:** a failing call reverts with `HopFailed(hop, reason)`, where `reason` is the
  callee's revert data, kept verbatim.

**State override.**
- The executor's code is placed at a fixed empty address.
- Its WETH balance is set by overriding WETH9's `balanceOf` mapping slot,
  keccak(address, 3). Slot 3 was checked on a real holder: `balanceOf` equals the stored value, and
  every run checks it again.
- Both endpoints support `stateOverride`: RPC_URL (publicnode) at recent blocks, and LOGS_RPC_URL
  (Infura) also at block 26,558,577. Publicnode refuses state that old (HTTP 403).

**Transaction gas** = 21,000 + calldata gas (EIP-2028) + the executor's measured gas, or the
EIP-7623 calldata floor if that is higher. Two parts are not included:
- **Refunds:** gas refunds are not visible to `gasleft()`, so this is gas before refunds. Refunds
  can lower it by at most a fifth.
- **The executor's own entry and exit:** the function dispatch and the encoding of the return data
  are not measured.

Every hop also includes the executor's two `balanceOf` reads.

**Runs** (`python -m validate`, `python -m validate --fresh`):

| | Block 26,558,577 (committed snapshot) | Block 26,564,177 (fresh) |
|---|---|---|
| Endpoint | Infura (archive) | publicnode |
| RPC requests for simulation | 51 | 8,224 |
| Time | 14.4 s | 97 s fetch + 650 s simulation |
| Negative cycles, depth ≥ 1 (all simulated at x*) | 26: 26 executed, 0 profitable | 4,518: 4,496 executed, 672 profitable |
| After-gas survivors, depth ≥ 0.1 (simulated at x*) | none | 3,681: 2,463 executed, 704 profitable |
| Model-valid loops among those | 25 + 0: all executed | 2,050 + 171: all executed |
| V2-only loops: predicted = simulated, to the wei | 12 of 12 (control set) | 12 of 12 control, 16 of 16 in the funnel |
| V3 model-valid loops, depth ≥ 1: \|predicted − simulated\| / predicted | median 2.1·10⁻⁷, max 7.2·10⁻⁴ | median 2.5·10⁻⁷, max 2.5·10⁻³ |
| Stale USD loops (top 10, filter off) | 10 revert `UniswapV2: TRANSFER_FAILED` | 10 revert `UniswapV2: TRANSFER_FAILED` |

**What the runs show.**
- **The V2 sizing is exact.** Every V2-only loop matched to the wei. The control set is every
  V2-only cycle with k ≤ 3 at depth ≥ 1, profitable or not, at 0.1 WETH.
- **The V3 model is accurate where the funnel says it is valid.** The largest errors are in loops
  that cross ticks.
- **Every revert is in a loop the funnel had already flagged "model not valid"** (fresh run, 1,240
  reverts). Most are `AS` (1,067) and `UniswapV2: INSUFFICIENT_OUTPUT_AMOUNT` (134): a tiny V3 pool
  without tick data delivered nothing. For example, the virtual reserves of PROS/PAXG
  `0xF65B8Fe0…04b5` claim 19.17 PAXG, but the pool holds 0.028 PAXG, so the next hop received 0.
  The other 39 have empty revert data.
- **The stale loops revert.** Their USD transfer fails (Findings).
- **At the main snapshot nothing is profitable after gas.** At the fresh block, model-valid loops
  executed at a profit (Findings, a volatile block).

**Measured gas per hop** (medians over successful hops; these replace the receipt estimates in the
funnel through `data/gas_simulated_26558577.json`):

| | Receipt estimate (Phase 4) | Simulated, block 26,558,577 | Simulated, block 26,564,177 |
|---|---|---|---|
| V2-style hop | 97,724 | 91,566.5 (34 hops, 61,056–106,038) | 89,841 (5,970 hops, 51,198–106,425) |
| V3 hop | 113,975.5 | 101,187 (103 hops, 61,630–145,276) | 107,427 (26,584 hops, 63,621–18,993,147) |
| Overhead per loop (calldata and executor) | none | 6,811 | 9,935 |
| Two-hop V2 loop (2 × WETH/WBTC) | 216,448 | 185,736 measured | |

The receipt estimate was 6–13% above the simulated medians. The likely reason, not measured, is
that the sampled receipts include a router's own work (permits, deadline checks, refunds), which
the executor does not do. The fresh run's V3 maximum is a single tBTC → cbBTC swap
that crossed many initialized ticks; the median is unaffected. The sizing still treats gas as a
cost per hop type. The simulated loop's actual transaction gas is in `data/validation_*.json` for
every loop.

## Optimisations & benchmarks

- **Write only profitable cycles.** DFS outputs negative cycles by default (`--all` writes every
  cycle, used by the tests).
- **Flat cycle storage.** Found cycles live in three preallocated arrays (offsets, edge ids,
  weights) instead of three vectors per cycle, sized by an untimed counting pass.
- **Pruned DFS and `solver auto`** (Path finding).

### Performance as pools are added

`python -m bench.run` (or `make bench`) reproduces everything below from the committed snapshot,
except state refresh, which needs `RPC_URL`. It also reruns the Path finding table. Raw results:
[bench/results.json](bench/results.json); `python -m bench.report` prints these tables from it.

**All numbers in this section and in the Path finding table come from the full run**
(`python -m bench.run`, about 35 minutes here, most of it in the k = 5 and Bellman-Ford runs on
the largest graphs).

**`python -m bench.run --quick`** (or `make bench-quick`) reproduces the main trend fast: real
pools up to 5,000, one random seed, k = 4, all five solvers, no synthetic graphs, no Path finding
table. It does state refresh only if `RPC_URL` is set, and writes to `bench/quick/` (not
committed), never to `bench/results.json`. Measured here:
- **Time:** 36 s wall, of which state refresh took about 25 s.
- **Negative cycles:** identical to the full run at every N.
- **Timings, from 500 pools up:** the plain DFS, pruned DFS, auto and Bellman-Ford medians were
  within 13% of the full run's.
- **Timings, below 500 pools and for Hop DP:** medians are a few microseconds (Hop DP's at most
  0.17 ms), and differences go up to 50%.

**Machine and conditions.**
- **Hardware and build:** 13th Gen Intel Core i5-13420H (12 logical CPUs, hybrid
  performance/efficiency cores), Windows 11 (10.0.26300), GCC 16.1.0 (MSYS2 UCRT64),
  `-O2 -std=c++17`, static linking.
- **Power:** plugged in, energy saver off, Windows power mode "Best performance" (power plan
  Balanced). The run records all of these at its start and end (`machine.power_at_start` /
  `power_at_end` in results.json), and they were the same at both.
- **Battery:** it fell from 64% to 51% during the run, plugged in throughout, so the charger did
  not fully cover the load.
- **Earlier numbers:** an earlier scaling run on battery with the default power mode was slower:
  most timings by about 1.9×, Bellman-Ford's by 1.2–3.7×. Its numbers are replaced here.
- **The old Path finding table:** its conditions were not recorded. Its 1,311 ms for the plain DFS
  at k = 5 with no filter (244 ms now) is consistent with battery or energy-saver mode, but that is
  not proven: it is also 2.8× slower than the on-battery scaling run, which took 475 ms on the
  same graph.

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
- **Stop rule:** a solver stops at the first N where its median passes 12 s. In this run, only
  Bellman-Ford did, at 100,000.
- **auto:** it ran the plain DFS at k = 3 and the pruned DFS at k ≥ 4, and its times match the
  solver it picked to within noise (results.json), so the tables leave it out.

![Solver runtime vs pools, k = 3](bench/runtime_k3.svg)
![Solver runtime vs pools, k = 4](bench/runtime_k4.svg)
![Solver runtime vs pools, k = 5](bench/runtime_k5.svg)

Median (p99) enumeration time:

| N | k | Plain DFS | Pruned DFS | Bellman-Ford | Hop DP | Negative cycles | Nodes, plain → pruned |
|---|---|---|---|---|---|---|---|
| 1,000 | 3 | 0.038 ms (0.042) | 0.013 ms (0.017) | 0.875 ms (1.83) | 0.005 ms (0.006) | 42 | 1,660 → 53 |
| 10,000 | 3 | 0.178 ms (0.280) | 0.222 ms (0.334) | 360 ms (432) | 0.259 ms (0.410) | 527 | 11,712 → 372 |
| 30,975 | 3 | 0.645 ms (0.869) | 0.835 ms (1.86) | 2,938 ms (3,357) | 0.720 ms (0.945) | 3,117 | 34,918 → 1,708 |
| 100,000 syn. | 3 | 4.21 ms (5.30) | 3.36 ms (4.12) | 24.1 s (24.9) | 1.89 ms (2.41) | 12,769 | 117,383 → 7,043 |
| 1,000 | 4 | 0.299 ms (0.582) | 0.029 ms (0.036) | 0.875 ms (1.83) | 0.007 ms (0.009) | 180 | 9,025 → 265 |
| 10,000 | 4 | 2.13 ms (2.65) | 0.747 ms (1.09) | 360 ms (432) | 0.312 ms (0.483) | 8,007 | 49,459 → 14,525 |
| 30,975 | 4 | 12.1 ms (12.8) | 5.76 ms (6.72) | 2,938 ms (3,357) | 0.736 ms (1.06) | 89,538 | 193,402 → 73,959 |
| 50,000 syn. | 4 | 48.8 ms (50.4) | 20.8 ms (24.9) | 8,510 ms (9,043) | 1.28 ms (1.80) | 283,391 | 577,080 → 192,107 |
| 100,000 syn. | 4 | 161 ms (170) | 65.5 ms (67.3) | 24.1 s (24.9) | 2.51 ms (3.14) | 813,640 | 1,706,466 → 516,343 |
| 1,000 | 5 | 2.19 ms (2.88) | 0.088 ms (0.146) | 0.875 ms (1.83) | 0.009 ms (0.016) | 794 | 53,970 → 1,159 |
| 10,000 | 5 | 23.5 ms (32.7) | 5.44 ms (7.48) | 360 ms (432) | 0.386 ms (0.538) | 76,170 | 408,098 → 59,277 |
| 20,000 | 5 | 33.6 ms (35.1) | 8.63 ms (10.4) | 2,335 ms (2,563) | 0.780 ms (1.05) | 120,282 | 552,398 → 95,445 |
| 30,975 | 5 | 224 ms (227) | 91.0 ms (97.6) | 2,938 ms (3,357) | 0.943 ms (1.60) | 1,390,587 | 2,555,192 → 731,108 |
| 50,000 syn. | 5 | 1,497 ms (1,516) | 526 ms (529) | 8,510 ms (9,043) | 1.76 ms (2.43) | 6,335,015 | 11,901,588 → 3,138,201 |
| 100,000 syn. | 5 | 6,115 ms (6,135) | 2,154 ms (2,178) | 24.1 s (24.9) | 3.17 ms (3.92) | 22,553,555 | 44,743,593 → 11,255,225 |

Every N (25, 50, 100, 200, 500, 1k, 2k, 5k, 10k, 20k, all, 50k, 100k), and the spread over the
random subsets, is in results.json and the charts. In the charts, the bars show the range of the
5 random-subset (or seed) medians.

**Where each solver crosses the budgets** (first N whose median is over budget):

| Solver | 100 ms | 12 s (one block) |
|---|---|---|
| Bellman-Ford | 5,000 (102 ms) | 100,000 (24.1 s) |
| Plain DFS, k = 5 | 30,975 (224 ms) | not crossed at 100,000 (6.1 s) |
| Pruned DFS / auto, k = 5 | 50,000 (526 ms / 524 ms) | not crossed at 100,000 (2.2 s) |
| Plain DFS, k = 4 | 100,000 (161 ms) | not crossed |
| Pruned DFS / auto, k = 4 | not crossed at 100,000 (66 ms) | not crossed |
| Plain, pruned, auto at k = 3; Hop DP at every k | not crossed at 100,000 | not crossed |

**What the numbers say.**
- **Search cost follows the negative cycles, not the pool count.** From 20,000 to 30,975 pools
  (+55%), k = 5 time rises 6.7× for the plain DFS and 10.5× for the pruned DFS. The last 11,000
  pools are the shallowest, and they lift the negative cycles from 120,282 to 1,390,587. Ordering
  by depth means the pools a depth filter would drop are exactly the expensive ones.
- **Pruning pays most on deep, small graphs.** At k = 5 the pruned DFS was 59× faster at 200 pools
  (0.323 → 0.005 ms) and 25× at 1,000. From 20,000 pools up it was 2.5–3.9× faster. At 100,000
  synthetic pools a full k = 5 search takes 2.2 s pruned and 6.1 s plain. Every seed stays under
  one block: 1.6–3.2 s pruned, 4.2–9.3 s plain.
- **At k = 3 the faster DFS depends on the graph.** On graphs of up to 5,000 pools (prefixes and
  random subsets) each wins on some, and no difference exceeds about 0.05 ms. From 10,000 to 30,975 real
  pools the plain DFS was faster on every graph, by up to 0.25 ms. On the 50k and 100k synthetic
  graphs the pruned DFS was faster on every seed, by up to 1.2 ms. `solver auto` keeps its k-only
  rule (Path finding).
- **Bellman-Ford is the one that degrades.** Its walk-length check needs about V rounds before
  it can prove a negative cycle, so on these graphs it costs O(V·E). It passes 100 ms at 5,000
  pools and one block at 100,000, and it returns 0 to 3 cycles whatever the size. Its timings
  also vary more with machine state than the DFS timings do. Between the on-battery run and this
  one, the DFS and Hop DP medians of 1 ms or more changed by 1.7–2.7× (most by about 1.9×), but
  Bellman-Ford's changed by anything from 1.2× to 3.7×.
- **Hop DP's median stays under 3.2 ms at every size and k.** It is a detector, not a lister
  (Path finding).
- **Random subsets agree with the prefixes in shape.** On the deeper half the random subsets
  are faster, because they hold fewer of the deepest, best-connected pools: at k = 5 and 20,000
  pools, plain DFS takes 25.4–31.4 ms against 33.6 ms for the prefix. Below 1,000 pools medians are
  a few microseconds, and timer noise sets the spread.

### State refresh

Time to re-read the state of the N deepest pools at a fresh block. For each run: one
`eth_blockNumber`, then Multicall3 batches of 500 calls sent one after another (`getReserves` per
V2 pool; `slot0` and `liquidity` per V3 pool), then decoding into reserves. Tick data is not
re-read, because it feeds only the depth estimate. Endpoint: `https://ethereum-rpc.publicnode.com`
(public, free). Median of 3 runs, no call failed.

![State refresh vs pools](bench/state_refresh.svg)

| N | Median | Min – max | Calls | RPC requests |
|---|---|---|---|---|
| 25 | 0.18 s | 0.17 – 0.42 s | 49 | 2 |
| 100 | 0.21 s | 0.19 – 0.23 s | 180 | 2 |
| 1,000 | 0.72 s | 0.59 – 0.74 s | 1,439 | 4 |
| 2,000 | 1.54 s | 1.28 – 1.64 s | 2,611 | 7 |
| 5,000 | 2.94 s | 2.25 – 3.53 s | 5,911 | 13 |
| 10,000 | 6.95 s | 6.71 – 7.18 s | 11,190 | 24 |
| 20,000 | 12.38 s | 12.04 – 12.50 s | 21,360 | 44 |
| 30,975 | 19.55 s | 18.98 – 19.85 s | 32,892 | 67 |

**State refresh, not search, is the bottleneck.** At 20,000 pools, re-reading state takes 12.38 s
(median; 12.04–12.50 s), already over one block. The k = 5 search on the same pools takes 8.63 ms
pruned and 33.6 ms plain: refresh takes about 1,400 times as long as the pruned search. Each request costs about 0.28–0.29 s at the
larger N, so refresh time grows linearly with the number of requests, and a faster search
alone would not help. The fix is to stop re-reading every pool: event-driven updates (Phase 7) apply each
block's `Sync` / `Swap` logs to only the pools that changed.

## Assumptions

- All pools are read at the same block.
- A V3 pool is modelled as a constant-product pool with virtual reserves, valid only while a trade stays within its current price range.
- Pools worth less than 1 WETH are excluded.
- Pools whose state is older than 30 days at the snapshot block are excluded by default (Staleness filter).
- Trade sizing, gas and the findings rest on the further assumptions listed in Trade sizing.

## Language choice

Put the fast language where the time goes. Fetching is I/O-bound (about 80% of its time is RPC
wait), so Python is fine there, and its arbitrary-precision integers reproduce on-chain maths
exactly. Graph search is CPU-bound and is what gets benchmarked, so it is
in C++17.

## How to reproduce

All results except simulation reproduce from the committed snapshots without any RPC access:
build the solver and run it, or run `pytest`. There are two snapshots, each with its `.meta.json`:
- `data/snapshot_26558577.json`, the main snapshot;
- `data/snapshot_26564177.json.gz`, the fresh block, gzipped.

The solver (through zlib), the oracle, `sizing`, `validate` and `bench` read plain or gzipped
JSON. They detect the gzip magic bytes, not the file name (`fetcher/snapshot_file.py`;
`python -m fetcher.snapshot_file compress F` writes a deterministic `.json.gz`). Fetching is only
needed for a new snapshot.

Requirements: Python 3.11+, a C++17 compiler (GCC or Clang), CMake 3.16+ and Ninja
(`pip install cmake ninja` works). The solver links zlib: the system's if CMake finds it, otherwise
CMake downloads and builds zlib 1.3.1.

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

Findings, simulation and validation:

```bash
make findings                      # python -m sizing.run --gas-file data/gas_simulated_26558577.json
make findings-fresh                # the same for data/snapshot_26564177.json.gz (no RPC, about 3 min)
make validate                      # python -m validate: simulate at block 26558577 (needs LOGS_RPC_URL, an archive node)
make validate-fresh                # python -m validate --fresh: new snapshot -> solve -> size -> simulate (RPC_URL)
make lifetime                      # python -m validate.lifetime: top 20 loops at N+1..N+10 (LOGS_RPC_URL)
make simsize                       # python -m validate.simsize --block B: size by simulation (LOGS_RPC_URL)
python -m fetcher.staleness --snapshot data/snapshot_<block>.json --endpoint logs   # add timestamps to an older snapshot
python -m simulate.executor        # recompile simulate/CycleExecutor.sol (needs py-solc-x)
```

Linting (optional): `pip install -r requirements-dev.txt` adds pyflakes; run
`python -m pyflakes fetcher oracle tests bench sizing simulate validate`.
Recompiling the executor (`python -m simulate.executor`) needs py-solc-x (also in
`requirements-dev.txt`); simulating uses the committed bytecode.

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

**Level 1: no RPC, the committed snapshots.** Everything in the write-up except the simulations
(which need an archive endpoint) can be checked this way. It needs Python 3.11+, a C++17 compiler,
CMake and Ninja; `pip` and the first CMake configure download packages (nlohmann/json for the
solver, and zlib if the system has none), but nothing talks to a blockchain node.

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

`pytest` includes the differential tests (C++ against the Python oracle on the latest committed
snapshot, which is now the gzipped fresh one, and on 200 random graphs). The schema tests cover
both snapshots. The two `dfs`/`oracle` commands print the same cycle counts.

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
