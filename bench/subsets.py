"""Pool subsets of the committed snapshot, and writing them as snapshots.

Two kinds of subset per pool count N:

  prefix  the N deepest pools (pool_rank_key): the order a bot adding pools
          by liquidity would follow. Deterministic.
  random  N pools drawn (seeded) from the 2N deepest. A robustness check:
          the result should not hinge on exactly which N pools are taken,
          while the pools stay of the same kind as the prefix (drawing
          from all 30,975 would give tiny graphs with almost no cycles).

A subset is written as a snapshot holding only the tokens its pools use,
so the solver's per-token work matches the subset, not the full token list.
"""

import json
import random
from decimal import Decimal
from pathlib import Path

from fetcher import snapshot_file

# Pool fields the solver reads (solver/src/snapshot.cpp). Others (V3 tick
# lists) are left out of subset files to keep them small.
SOLVER_POOL_FIELDS = [
    "address", "dex", "model", "token0", "token1", "reserve0", "reserve1",
    "fee_bps", "value_weth", "depth_1pct_weth",
]


def load_snapshot(path: Path) -> dict:
    """Plain or gzip-compressed JSON (fetcher/snapshot_file.py)."""
    return snapshot_file.load(path)


def pool_depth(pool: dict) -> Decimal:
    """A pool's depth: the smaller of its two directions' 1% depths.

    Why the smaller: both swap directions become graph edges, and a pool
    is only as usable as its shallower side.
    """
    depth0 = Decimal(pool["depth_1pct_weth"][0])
    depth1 = Decimal(pool["depth_1pct_weth"][1])
    if depth0 < depth1:
        return depth0
    return depth1


def pool_rank_key(pool: dict) -> tuple:
    """Sort key, deepest first: depth, then value (the tie-break), then
    address so the order is fully deterministic."""
    return (-pool_depth(pool), -Decimal(pool["value_weth"]), pool["address"])


def pools_by_depth(snapshot: dict) -> list[dict]:
    return sorted(snapshot["pools"], key=pool_rank_key)


def prefix_subset(ranked: list[dict], n: int) -> list[dict]:
    """The n deepest pools, in rank order."""
    return ranked[:n]


def random_subset(ranked: list[dict], n: int, seed: int) -> list[dict]:
    """n pools drawn without replacement from the 2n deepest (or from all,
    if there are fewer), kept in rank order. Same seed, same subset."""
    candidates = ranked[:2 * n]
    rng = random.Random(seed)
    chosen = set(rng.sample(range(len(candidates)), n))
    subset = []
    for index, pool in enumerate(candidates):
        if index in chosen:
            subset.append(pool)
    return subset


def tokens_used(snapshot: dict, pools: list[dict], start: str) -> list[dict]:
    """Snapshot token entries used by these pools, plus start, in snapshot
    order (the solver needs start present even if no pool touches it)."""
    used = {start.lower()}
    for pool in pools:
        used.add(pool["token0"].lower())
        used.add(pool["token1"].lower())
    tokens = []
    for token in snapshot["tokens"]:
        if token["address"].lower() in used:
            tokens.append(token)
    return tokens


def solver_fields(pool: dict) -> dict:
    trimmed = {}
    for field in SOLVER_POOL_FIELDS:
        trimmed[field] = pool[field]
    return trimmed


def write_subset(path: Path, snapshot: dict, tokens: list[dict], pools: list[dict]) -> None:
    """A snapshot file the solver can load: same chain and block, the given
    tokens, the given pools with only the fields the solver reads."""
    trimmed = []
    for pool in pools:
        trimmed.append(solver_fields(pool))
    content = {
        "chain_id": snapshot["chain_id"],
        "block": snapshot["block"],
        "fetched_at_utc": snapshot["fetched_at_utc"],
        "tokens": tokens,
        "pools": trimmed,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(content, file)
