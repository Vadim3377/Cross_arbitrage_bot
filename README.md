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

**One block.** Every read is pinned to a single block number, as required in §5.

**Which pools.** Enumerating every pair ever created (over 500,000 on Uniswap V2) is slow, and almost
all of them are empty. Instead, I take 42 major tokens and ask each factory contract whether a pool
exists for each pair: `getPair` on Uniswap V2 and SushiSwap, `getPool` for each of Uniswap V3's four
fee tiers. Token addresses are verified against their on-chain `symbol()` and `decimals()` before use.

**Batching.** Thousands of reads are bundled through Multicall3 into 24 RPC requests.

**V2 is not enough.** Uniswap V2 and SushiSwap gave only 46 pools worth at least 10 WETH: liquidity
has moved to Uniswap V3. A V3 pool concentrates liquidity in price ranges, but inside its current
range it behaves exactly like a constant-product pool with virtual reserves

$$x = \frac{L}{\sqrt{P}}, \qquad y = L\sqrt{P},$$

where $L$ is the active liquidity and $\sqrt{P}$ comes from the pool's `sqrtPriceX96`. So V3 pools
enter the same edge model as V2 pools, with their own fee. Of 459 V3 pools found, 262 had no
liquidity in range and were dropped.

**Minimum size.** A nearly empty pool can show a large price gap that disappears at any real trade
size, so pools are filtered by value in WETH (real token balances, priced through each token's
deepest WETH pool):

| Min WETH | Uniswap V2 | SushiSwap | Uniswap V3 | Total | Tokens |
|---|---|---|---|---|---|
| 0 | 178 | 108 | 197 | 483 | 42 |
| 1 | 50 | 26 | 131 | **207** | 40 |
| 10 | 29 | 17 | 95 | 141 | 39 |

I use 1 WETH (207 pools, 40 tokens, block 26557763), with 10 WETH as a comparison.

**Speed.** Updating the snapshot with `--refresh` takes 106 s, of which 76% is waiting on RPC. It
re-reads only the tracked pools: the 30,975 pools in the latest snapshot plus any created since, out
of 609,054 known. `--refresh --full-state` re-reads every known pool (about 14 minutes; see
"How to reproduce").

## Path finding

TODO

## Trade sizing

TODO

## Optimisations & benchmarks

TODO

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
