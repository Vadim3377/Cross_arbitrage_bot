"""Pool valuation: a pool is worth at most twice its thinner side.

Regression test for the first full-discovery snapshot, where one-sided V3
pools (a few WETH plus a pile of a token whose only market was that pool)
were valued at thousands of WETH.
"""

from fetcher.liquidity import token_prices, value_pools
from fetcher.models import Pool

WETH = "0x" + "c0" * 20
TOKEN = "0x" + "aa" * 20
OTHER = "0x" + "bb" * 20
ONE = 10**18


def make_pool(address: str, token0: str, token1: str, reserves: tuple[int, int], balances: tuple[int, int]) -> Pool:
    return Pool(
        address=address,
        dex="test",
        model="v2",
        token0=token0,
        token1=token1,
        reserve0=reserves[0],
        reserve1=reserves[1],
        balance0=balances[0],
        balance1=balances[1],
        fee_bps=30,
    )


def test_v2_pool_is_twice_one_side():
    """Balanced pool, 10 WETH + 20,000 TOKEN at 1 TOKEN = 0.0005 WETH."""
    pool = make_pool("0x01", TOKEN, WETH, (20_000 * ONE, 10 * ONE), (20_000 * ONE, 10 * ONE))
    prices, unpriced = token_prices([pool], WETH, ONE)
    assert unpriced == {}
    valued, _ = value_pools([pool], prices)
    assert valued[0].value_weth_wei == 20 * ONE


def test_one_sided_pool_is_worth_twice_its_thin_side():
    """28 WETH plus a million TOKEN priced by this very pool: worth 56 WETH,
    not the ~thousands of WETH the TOKEN pile is "worth" at spot."""
    reserves = (1_000 * ONE, 1_000 * ONE)          # spot: 1 TOKEN = 1 WETH
    balances = (1_000_000 * ONE, 28 * ONE)         # mostly TOKEN
    pool = make_pool("0x02", TOKEN, WETH, reserves, balances)
    prices, _ = token_prices([pool], WETH, ONE)
    valued, _ = value_pools([pool], prices)
    assert valued[0].value_weth_wei == 56 * ONE


def test_price_reference_needs_real_weth():
    """A pool holding almost no WETH cannot set a token's price, however
    much of the token it holds."""
    pool = make_pool("0x03", TOKEN, WETH, (ONE, ONE), (10**9 * ONE, ONE // 10))
    prices, unpriced = token_prices([pool], WETH, ONE)
    assert TOKEN not in prices
    assert unpriced[TOKEN] == "no WETH pool worth >= 1 WETH"


def test_non_weth_pool_uses_both_prices():
    """TOKEN/OTHER pool, each side priced through its own WETH pool; the
    thinner side (in WETH) decides."""
    token_weth = make_pool("0x04", TOKEN, WETH, (100 * ONE, 100 * ONE), (100 * ONE, 100 * ONE))
    other_weth = make_pool("0x05", OTHER, WETH, (200 * ONE, 100 * ONE), (200 * ONE, 100 * ONE))
    pair = make_pool("0x06", TOKEN, OTHER, (10 * ONE, 20 * ONE), (10 * ONE, 4 * ONE))
    prices, _ = token_prices([token_weth, other_weth, pair], WETH, ONE)
    valued, _ = value_pools([pair], prices)
    # TOKEN side: 10 TOKEN x 1 WETH = 10 WETH; OTHER side: 4 OTHER x 0.5 WETH = 2 WETH.
    assert valued[0].value_weth_wei == 4 * ONE
