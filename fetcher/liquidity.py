"""Estimate each pool's value in WETH so shallow pools can be filtered out.

Shallow pools produce fake "opportunities": a tiny pool with a stale price
looks profitable on paper but cannot absorb a trade worth executing. All
values are integer wei so the filter is exact and reproducible.

Value is measured from the tokens a pool really holds (balances), while
prices come from its reserves. The distinction matters for V3: its virtual
reserves can be far larger than what it holds, but they give the exact spot
price. Its real balances are the opposite: true amounts, but lopsided
(concentrated liquidity can sit almost entirely in one token).
"""

from fetcher.models import Pool

DROP_EMPTY_RESERVES = "empty reserves"
DROP_NO_WETH_PRICE = "no WETH price for either token"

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


def deepest_weth_pools(pools: list[Pool], weth: str) -> dict[str, Pool]:
    """For each token, its WETH pool (any DEX) holding the most WETH.

    The deepest pool gives the most trustworthy price: it is the hardest to
    push away from the market price.
    """
    deepest: dict[str, Pool] = {}
    for pool in pools:
        if not contains(pool, weth) or not has_reserves(pool):
            continue
        token = other_token(pool, weth)
        weth_balance, _ = balances_for(pool, weth)
        current = deepest.get(token)
        if current is None:
            deepest[token] = pool
            continue
        current_weth_balance, _ = balances_for(current, weth)
        if weth_balance > current_weth_balance:
            deepest[token] = pool
    return deepest


def value_via(pool: Pool, token: str, price_num: int, price_den: int) -> int:
    """Pool value in wei of WETH, pricing everything through `token`.

    The other token's balance is converted into `token` at this pool's spot
    price (reserve_token / reserve_other), then the total is converted to
    WETH at price_num / price_den WETH-wei per token unit. One division at
    the end keeps the integer rounding error to a single wei.

    For a V2 pool (balances == reserves) this equals 2 x one side, the usual
    V2 rule, because both sides hold equal value.
    """
    balance_token, balance_other = balances_for(pool, token)
    reserve_token, reserve_other = reserves_for(pool, token)
    numerator = (balance_token * reserve_other + balance_other * reserve_token) * price_num
    denominator = reserve_other * price_den
    return numerator // denominator


def value_in_weth_wei(pool: Pool, weth: str, reference: dict[str, Pool]) -> int | None:
    """Pool value in wei of WETH, or None if no side can be priced.

    A pool containing WETH is priced through WETH itself (price 1). Otherwise
    each side is priced through its reference WETH pool and we take the
    smaller estimate, so one mispriced reference cannot inflate the value.
    """
    if contains(pool, weth):
        return value_via(pool, weth, 1, 1)

    estimates: list[int] = []
    for token in (pool.token0, pool.token1):
        reference_pool = reference.get(token)
        if reference_pool is None:
            continue
        ref_token_reserve, ref_weth_reserve = reserves_for(reference_pool, token)
        estimates.append(value_via(pool, token, ref_weth_reserve, ref_token_reserve))

    if len(estimates) == 0:
        return None
    return min(estimates)


def assign_values(pools: list[Pool], weth: str) -> tuple[list[Pool], dict[str, int]]:
    """Set value_weth_wei on every pool that can be valued.

    Returns those pools and counts of the ones left out, by reason. No
    minimum is applied here: the snapshot keeps every valued pool, and each
    consumer picks its own minimum, so trying another threshold does not
    need a new fetch.
    """
    reference = deepest_weth_pools(pools, weth)
    valued: list[Pool] = []
    dropped = {DROP_EMPTY_RESERVES: 0, DROP_NO_WETH_PRICE: 0}
    for pool in pools:
        if not has_reserves(pool):
            dropped[DROP_EMPTY_RESERVES] += 1
            continue
        value = value_in_weth_wei(pool, weth, reference)
        if value is None:
            dropped[DROP_NO_WETH_PRICE] += 1
            continue
        pool.value_weth_wei = value
        valued.append(pool)
    return valued, dropped


def pools_at_least(pools: list[Pool], min_value_wei: int) -> list[Pool]:
    """Pools (already valued by assign_values) worth at least min_value_wei."""
    kept: list[Pool] = []
    for pool in pools:
        if pool.value_weth_wei >= min_value_wei:
            kept.append(pool)
    return kept
