"""Estimate each pool's value in WETH and drop pools too shallow to matter.

Shallow pools produce fake "opportunities": a tiny pool with a stale price
looks profitable on paper but cannot absorb a trade worth executing. All
values are integer wei so the filter is exact and reproducible.
"""

from fetcher.models import Pool

DROP_EMPTY_RESERVES = "empty reserves"
DROP_NO_WETH_PRICE = "no WETH price for either token"
DROP_BELOW_THRESHOLD = "value below MIN_LIQUIDITY_WETH"


def reserves_for(pool: Pool, token: str) -> tuple[int, int]:
    """(reserve of `token`, reserve of the other token) in this pool."""
    if pool.token0 == token:
        return pool.reserve0, pool.reserve1
    return pool.reserve1, pool.reserve0


def contains(pool: Pool, token: str) -> bool:
    return pool.token0 == token or pool.token1 == token


def has_reserves(pool: Pool) -> bool:
    return pool.reserve0 > 0 and pool.reserve1 > 0


def deepest_weth_pools(pools: list[Pool], weth: str) -> dict[str, Pool]:
    """For each token, its WETH pool with the most WETH in it.

    The deepest pool gives the most trustworthy price: it is the hardest to
    push away from the market price.
    """
    deepest: dict[str, Pool] = {}
    for pool in pools:
        if not contains(pool, weth) or not has_reserves(pool):
            continue
        weth_reserve, _other_reserve = reserves_for(pool, weth)
        other_token = pool.token1
        if pool.token1 == weth:
            other_token = pool.token0
        current = deepest.get(other_token)
        if current is None:
            deepest[other_token] = pool
            continue
        current_weth_reserve, _ = reserves_for(current, weth)
        if weth_reserve > current_weth_reserve:
            deepest[other_token] = pool
    return deepest


def value_in_weth_wei(pool: Pool, weth: str, reference: dict[str, Pool]) -> int | None:
    """Pool value in wei of WETH, or None if no side can be priced.

    A V2 pool holds equal value on both sides, so value = 2 x one side.
    For a pool without WETH we price each side through its reference pool and
    take the smaller estimate, so one mispriced reference cannot inflate it.
    """
    if contains(pool, weth):
        weth_reserve, _other_reserve = reserves_for(pool, weth)
        return 2 * weth_reserve

    estimates: list[int] = []
    for token in (pool.token0, pool.token1):
        reference_pool = reference.get(token)
        if reference_pool is None:
            continue
        token_reserve_here, _ = reserves_for(pool, token)
        ref_token_reserve, ref_weth_reserve = reserves_for(reference_pool, token)
        estimates.append(2 * token_reserve_here * ref_weth_reserve // ref_token_reserve)

    if len(estimates) == 0:
        return None
    return min(estimates)


def filter_by_liquidity(
    pools: list[Pool], weth: str, min_value_wei: int
) -> tuple[list[Pool], dict[str, int]]:
    """Keep pools worth at least min_value_wei; count drops by reason."""
    reference = deepest_weth_pools(pools, weth)
    kept: list[Pool] = []
    dropped = {DROP_EMPTY_RESERVES: 0, DROP_NO_WETH_PRICE: 0, DROP_BELOW_THRESHOLD: 0}
    for pool in pools:
        if not has_reserves(pool):
            dropped[DROP_EMPTY_RESERVES] += 1
            continue
        value = value_in_weth_wei(pool, weth, reference)
        if value is None:
            dropped[DROP_NO_WETH_PRICE] += 1
            continue
        if value < min_value_wei:
            dropped[DROP_BELOW_THRESHOLD] += 1
            continue
        kept.append(pool)
    return kept, dropped
