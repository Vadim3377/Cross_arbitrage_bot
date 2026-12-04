"""Seeded random snapshots for differential testing.

Real data has one fixed shape. Random graphs cover what it may not: few or
many tokens, many parallel pools on one pair (2-hop cycles), extreme reserve
ratios, every fee tier, and pool values exactly on the --min-weth boundary.
"""

import random

FEE_TIERS_BPS = [1, 5, 30, 100]
MIN_WETH_CHOICES = ["0", "0.5", "1", "10"]
WEI_PER_WETH = 10**18
WETH_POOL_SHARE = 0.3

# Values exactly at, just below and just above common thresholds, so the
# exact comparison in both implementations is exercised.
BOUNDARY_VALUES = [
    "1.000000000000000000",
    "0.999999999999999999",
    "1.000000000000000001",
    "10.000000000000000000",
    "0.500000000000000000",
]


def fake_address(index: int) -> str:
    """Distinct addresses that sort in index order, like real token0 < token1."""
    return f"0x{index + 1:040x}"


def format_weth(wei: int) -> str:
    return f"{wei // WEI_PER_WETH}.{wei % WEI_PER_WETH:018d}"


def random_value_weth(rng: random.Random) -> str:
    if rng.random() < 0.2:
        return rng.choice(BOUNDARY_VALUES)
    return format_weth(rng.randint(0, 50 * WEI_PER_WETH))


def random_reserve(rng: random.Random) -> str:
    """Magnitudes from 1 to 1e30, so edge weights span a wide range."""
    return str(rng.randint(1, 10**rng.randint(3, 30)))


def random_pair(rng: random.Random, num_tokens: int) -> tuple[int, int]:
    """Two distinct token indices. Token 0 (WETH, the start) is picked more
    often than chance: without that, most random graphs have no cycle
    through it and the test would compare two empty lists."""
    if rng.random() < WETH_POOL_SHARE:
        return 0, rng.randint(1, num_tokens - 1)
    a, b = rng.sample(range(num_tokens), 2)
    return a, b


def random_pool(rng: random.Random, num_tokens: int, pool_index: int) -> dict:
    a, b = random_pair(rng, num_tokens)
    low = min(a, b)
    high = max(a, b)
    return {
        "address": fake_address(1000 + pool_index),
        "dex": "random",
        "model": "v2",
        "token0": fake_address(low),
        "token1": fake_address(high),
        "reserve0": random_reserve(rng),
        "reserve1": random_reserve(rng),
        "fee_bps": rng.choice(FEE_TIERS_BPS),
        "value_weth": random_value_weth(rng),
        "depth_1pct_weth": [random_value_weth(rng), random_value_weth(rng)],
    }


def random_case(seed: int) -> tuple[dict, int, str, str]:
    """(snapshot, k, min_weth, min_depth) for one seed. Token 0 is always "WETH"."""
    rng = random.Random(seed)
    num_tokens = rng.randint(5, 40)
    num_pools = rng.randint(num_tokens, 3 * num_tokens)

    tokens = []
    for index in range(num_tokens):
        symbol = f"T{index}"
        if index == 0:
            symbol = "WETH"
        tokens.append({"address": fake_address(index), "symbol": symbol, "decimals": 18})

    pools = []
    for pool_index in range(num_pools):
        pools.append(random_pool(rng, num_tokens, pool_index))

    snapshot = {
        "chain_id": 1,
        "block": seed,
        "fetched_at_utc": "random",
        "tokens": tokens,
        "pools": pools,
    }
    k = rng.randint(2, 4)
    min_weth = rng.choice(MIN_WETH_CHOICES)
    min_depth = rng.choice(MIN_WETH_CHOICES)
    return snapshot, k, min_weth, min_depth
