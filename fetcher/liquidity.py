"""Token prices in WETH and each pool's value in WETH.

Shallow pools produce fake "opportunities": a tiny pool with a stale price
looks profitable on paper but cannot absorb a trade worth executing. All
values are integer wei so filters are exact and reproducible.

Value is measured from the tokens a pool really holds (balances), while
prices come from reserves. The distinction matters for V3: its virtual
reserves can be far larger than what it holds, but they give the exact spot
price. Its real balances are the opposite: true amounts, but lopsided
(concentrated liquidity can sit almost entirely in one token).
"""

from fetcher.models import Pool

DROP_EMPTY_RESERVES = "empty reserves"
DROP_UNPRICED_TOKEN = "token without a WETH price"

UNPRICED_NO_WETH_POOL = "no WETH pool"
UNPRICED_SHALLOW_WETH_POOL = "no WETH pool worth >= 1 WETH"

WEI_PER_WETH = 10**18


def format_weth(wei: int) -> str:
    """Wei as an exact WETH decimal string, e.g. 1500000000000000000 -> "1.500000000000000000".

    Exact and float-free, like every other amount in the snapshot.
    """
    whole = wei // WEI_PER_WETH
    fraction = wei % WEI_PER_WETH
    return f"{whole}.{fraction:018d}"


def reserves_for(pool: Pool, token: str) -> tuple[int, int]:
    """(reserve of `token`, reserve of the other token) in this pool."""
    if pool.token0 == token:
        return pool.reserve0, pool.reserve1
    return pool.reserve1, pool.reserve0


def balances_for(pool: Pool, token: str) -> tuple[int, int]:
    """(balance of `token`, balance of the other token) in this pool."""
    if pool.token0 == token:
        return pool.balance0, pool.balance1
    return pool.balance1, pool.balance0


def other_token(pool: Pool, token: str) -> str:
    if pool.token0 == token:
        return pool.token1
    return pool.token0


def contains(pool: Pool, token: str) -> bool:
    return pool.token0 == token or pool.token1 == token


def has_reserves(pool: Pool) -> bool:
    return pool.reserve0 > 0 and pool.reserve1 > 0


def value_via(pool: Pool, token: str, price_num: int, price_den: int) -> int:
    """One estimate of the pool's value in wei of WETH: twice what its
    `token` side is worth, at price_num / price_den WETH-wei per token unit.

    Only the token's own balance is used. Summing both sides at the pool's
    spot price looks natural but is wrong for one-sided V3 positions: a
    pool holding 28 WETH and a pile of a token whose only market is this
    pool was valued at ~28,000 WETH, because the pile was converted at a
    price nobody could sell it at. Doubling one side is the usual V2 rule
    (both sides hold equal value there), so V2 values are unchanged.
    value_pools takes the smaller of the two sides' estimates, so a pool
    is worth at most twice its thinner side.
    """
    balance_token, _ = balances_for(pool, token)
    return 2 * balance_token * price_num // price_den


def token_prices(
    pools: list[Pool], weth: str, min_reference_wei: int
) -> tuple[dict[str, tuple[int, int]], dict[str, str]]:
    """Each token's WETH price, from its deepest WETH pool worth >= min_reference_wei.

    "Deepest" means holding the most WETH: the pool hardest to push away
    from the market price. The price is that pool's spot rate, as
    (WETH-wei, token units). Tokens with no qualifying pool are unpriced;
    the second result gives the reason for each.
    """
    best: dict[str, Pool] = {}
    has_weth_pool: set[str] = set()
    for pool in pools:
        if not contains(pool, weth) or not has_reserves(pool):
            continue
        token = other_token(pool, weth)
        has_weth_pool.add(token)
        if value_via(pool, weth, 1, 1) < min_reference_wei:
            continue
        current = best.get(token)
        if current is None:
            best[token] = pool
            continue
        weth_balance, _ = balances_for(pool, weth)
        current_weth_balance, _ = balances_for(current, weth)
        if weth_balance > current_weth_balance:
            best[token] = pool

    prices: dict[str, tuple[int, int]] = {weth: (1, 1)}
    for token, reference in best.items():
        token_reserve, weth_reserve = reserves_for(reference, token)
        prices[token] = (weth_reserve, token_reserve)

    unpriced: dict[str, str] = {}
    for pool in pools:
        for token in (pool.token0, pool.token1):
            if token in prices or token in unpriced:
                continue
            if token in has_weth_pool:
                unpriced[token] = UNPRICED_SHALLOW_WETH_POOL
            else:
                unpriced[token] = UNPRICED_NO_WETH_POOL
    return prices, unpriced


def value_pools(
    pools: list[Pool], prices: dict[str, tuple[int, int]]
) -> tuple[list[Pool], dict[str, int]]:
    """Set value_weth_wei on every pool whose two tokens both have a price.

    Each side gives an estimate (the whole pool priced through that token);
    we keep the smaller, so one mispriced token cannot inflate the value.
    Returns the valued pools and counts of the others by reason.
    """
    valued: list[Pool] = []
    dropped = {DROP_EMPTY_RESERVES: 0, DROP_UNPRICED_TOKEN: 0}
    for pool in pools:
        if not has_reserves(pool):
            dropped[DROP_EMPTY_RESERVES] += 1
            continue
        if pool.token0 not in prices or pool.token1 not in prices:
            dropped[DROP_UNPRICED_TOKEN] += 1
            continue
        price0 = prices[pool.token0]
        price1 = prices[pool.token1]
        estimate0 = value_via(pool, pool.token0, price0[0], price0[1])
        estimate1 = value_via(pool, pool.token1, price1[0], price1[1])
        pool.value_weth_wei = min(estimate0, estimate1)
        valued.append(pool)
    return valued, dropped


def pools_at_least(pools: list[Pool], min_value_wei: int) -> list[Pool]:
    """Pools (already valued) worth at least min_value_wei."""
    kept: list[Pool] = []
    for pool in pools:
        if pool.value_weth_wei >= min_value_wei:
            kept.append(pool)
    return kept
