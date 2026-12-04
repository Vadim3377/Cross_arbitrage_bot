"""Virtual reserves must reproduce the pool's price.

Compared with exact fractions, so the only error measured is the floor
rounding inside virtual_reserves, not float error in the test itself.
"""

import json
from fractions import Fraction
from pathlib import Path

import pytest

from fetcher.config import MODEL_V3_VIRTUAL
from fetcher.v3math import Q96, virtual_reserves

MAX_RELATIVE_ERROR = Fraction(1, 10**9)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def relative_price_error(liquidity: int, sqrt_price_x96: int) -> Fraction:
    """|r1/r0 - (sqrtP/2**96)**2| / (sqrtP/2**96)**2, computed exactly."""
    reserve0, reserve1 = virtual_reserves(liquidity, sqrt_price_x96)
    implied = Fraction(reserve1, reserve0)
    expected = Fraction(sqrt_price_x96 * sqrt_price_x96, Q96 * Q96)
    return abs(implied - expected) / expected


@pytest.mark.parametrize(
    "liquidity, sqrt_price_x96",
    [
        (10**18, Q96),                    # price 1
        (10**18, 2 * Q96),                # price 4
        (10**20, Q96 // 3),               # price ~1/9
        # Order of magnitude of a WETH/USDC pool: price ~ 1e-9 (USDC 6 dec / WETH 18 dec).
        (10**18, 4 * 10**24),
        # A large price, as when token1 has more decimals than token0.
        (10**15, 10**33),
    ],
)
def test_virtual_reserves_reproduce_price(liquidity: int, sqrt_price_x96: int):
    assert relative_price_error(liquidity, sqrt_price_x96) < MAX_RELATIVE_ERROR


def test_price_one_gives_equal_reserves():
    assert virtual_reserves(10**18, Q96) == (10**18, 10**18)


def test_zero_liquidity_gives_zero_reserves():
    assert virtual_reserves(0, Q96) == (0, 0)


def test_rejects_uninitialised_pool():
    with pytest.raises(ValueError):
        virtual_reserves(10**18, 0)


def committed_v3_pools() -> list[dict]:
    pools = []
    for path in sorted(DATA_DIR.glob("snapshot_*.json")):
        if path.name.endswith(".meta.json"):
            continue
        with open(path, encoding="utf-8") as file:
            for pool in json.load(file)["pools"]:
                if pool["model"] == MODEL_V3_VIRTUAL:
                    pools.append(pool)
    return pools


def rounding_bound(reserve0: int, reserve1: int) -> Fraction:
    """Largest relative price error that flooring both reserves can cause.

    With exact values x0, x1 and floors r0, r1: r1/x1 is in (1 - 1/x1, 1] and
    x0/r0 is in [1, 1 + 1/r0), so the implied price is off by less than
    max(1/x1, 1/r0) <= 1/r0 + 1/r1. Small virtual reserves (e.g. WBTC, 8
    decimals, against USDC) can exceed 1e-9 for this reason alone.
    """
    return Fraction(1, reserve0) + Fraction(1, reserve1)


def test_committed_v3_pools_reproduce_price():
    """Every V3 pool in a committed snapshot: stored reserves match its price
    to within the error integer rounding allows."""
    pools = committed_v3_pools()
    if len(pools) == 0:
        pytest.skip("no V3 pools in committed snapshots")
    for pool in pools:
        liquidity = int(pool["liquidity"])
        sqrt_price_x96 = int(pool["sqrt_price_x96"])
        reserve0 = int(pool["reserve0"])
        reserve1 = int(pool["reserve1"])
        assert (reserve0, reserve1) == virtual_reserves(liquidity, sqrt_price_x96), pool["address"]
        error = relative_price_error(liquidity, sqrt_price_x96)
        assert error < rounding_bound(reserve0, reserve1), pool["address"]
