"""Depth: how much input it takes to move a pool's marginal price by 1%.

Pool value says how much a pool holds; depth says how much it can actually
absorb. They differ a lot for V3, where liquidity can sit far from the
current price: a pool can hold many WETH yet move 1% on a tiny trade.

Definition (per swap direction): the input amount after which the marginal
price of the input token, in units of the output token, has fallen to 99%
of its starting value. The amount is then valued in WETH.

Maths is done in Decimal with 60 significant digits, so results do not
depend on float rounding.
"""

from decimal import ROUND_FLOOR, Decimal, localcontext

from fetcher.config import MODEL_V2
from fetcher.models import Pool

PRICE_RATIO = Decimal("0.99")
PRECISION = 60
TICK_BASE = Decimal("1.0001")
Q96 = Decimal(2**96)


def gamma(fee_bps: int) -> Decimal:
    """Fraction of the input that is actually swapped after the fee."""
    return 1 - Decimal(fee_bps) / 10000


def v2_depth_amount(reserve_in: int, fee_bps: int) -> Decimal:
    """Input (in input-token units) that moves a V2 pool's price by 1%.

    With reserves x (input token) and y, input a and g = gamma:
        output        = g*a*y / (x + g*a)
        new reserves  x' = x + a            (the whole input, fee included, stays)
                      y' = y - output = x*y / (x + g*a)
    The marginal rate is g*y/x before and g*y'/x' after, so their ratio is
        r(a) = x^2 / ((x + g*a) * (x + a)).
    Setting r(a) = q (here 0.99) gives g*a^2 + (1+g)*x*a + x^2*(1 - 1/q) = 0,
    whose positive root is
        a = x * ( -(1+g) + sqrt((1+g)^2 + 4*g*(1/q - 1)) ) / (2*g).
    Depth is proportional to the input reserve; the fee changes it slightly.
    """
    with localcontext() as context:
        context.prec = PRECISION
        g = gamma(fee_bps)
        x = Decimal(reserve_in)
        discriminant = (1 + g) ** 2 + 4 * g * (1 / PRICE_RATIO - 1)
        return x * (-(1 + g) + discriminant.sqrt()) / (2 * g)


def sqrt_price_at_tick(tick: int) -> Decimal:
    """sqrt(1.0001^tick): the sqrt price at which the pool crosses `tick`."""
    with localcontext() as context:
        context.prec = PRECISION
        return TICK_BASE ** (Decimal(tick) / 2)


def walk_down(sqrt_price: Decimal, liquidity: Decimal, current_tick: int,
              ticks: list[tuple[int, int]], lowest: int, target: Decimal) -> tuple[Decimal, bool]:
    """Token0 needed (before fee) to push sqrt price down to `target`.

    Inside a tick range liquidity L is constant and moving from sqrt price
    s to s' < s takes L * (1/s' - 1/s) of token0. Each initialized tick t
    passed on the way down changes L by -liquidityNet(t). Below `lowest` we
    do not know the ticks, so the walk stops there and reports truncation.
    Returns (amount, truncated).
    """
    amount = Decimal(0)
    for tick, net in reversed(ticks):
        if tick > current_tick:
            continue
        tick_price = sqrt_price_at_tick(tick)
        if tick_price <= target:
            return amount + liquidity * (1 / target - 1 / sqrt_price), False
        amount += liquidity * (1 / tick_price - 1 / sqrt_price)
        sqrt_price = tick_price
        liquidity = liquidity - net
        if liquidity < 0:
            raise ValueError("liquidity went negative while walking ticks")
    edge_price = sqrt_price_at_tick(lowest)
    if edge_price <= target:
        return amount + liquidity * (1 / target - 1 / sqrt_price), False
    return amount + liquidity * (1 / edge_price - 1 / sqrt_price), True


def walk_up(sqrt_price: Decimal, liquidity: Decimal, current_tick: int,
            ticks: list[tuple[int, int]], highest: int, target: Decimal) -> tuple[Decimal, bool]:
    """Token1 needed (before fee) to push sqrt price up to `target`.

    Mirror of walk_down: moving from s to s' > s takes L * (s' - s) of
    token1, and crossing tick t upward changes L by +liquidityNet(t).
    """
    amount = Decimal(0)
    for tick, net in ticks:
        if tick <= current_tick:
            continue
        tick_price = sqrt_price_at_tick(tick)
        if tick_price >= target:
            return amount + liquidity * (target - sqrt_price), False
        amount += liquidity * (tick_price - sqrt_price)
        sqrt_price = tick_price
        liquidity = liquidity + net
        if liquidity < 0:
            raise ValueError("liquidity went negative while walking ticks")
    edge_price = sqrt_price_at_tick(highest)
    if edge_price >= target:
        return amount + liquidity * (target - sqrt_price), False
    return amount + liquidity * (edge_price - sqrt_price), True


def v3_depth_amount(pool: Pool, zero_for_one: bool) -> tuple[Decimal, bool]:
    """Input (in input-token units, fee included) that moves a V3 pool 1%.

    Price P = s^2 is token1 per token0. Selling token0 must lower P to 99%,
    so s falls to s*sqrt(0.99). Selling token1 must lower token0-per-token1
    to 99%, i.e. raise P to P/0.99, so s rises to s/sqrt(0.99).
    V3 takes the fee from the input before swapping, so the input needed is
    the swapped amount divided by gamma.

    With pool.ticks the walk crosses initialized ticks exactly. Without
    them (pool.ticks is None) the current liquidity is assumed to extend
    forever: the "in-range only" estimate. Returns (amount, truncated).
    """
    with localcontext() as context:
        context.prec = PRECISION
        sqrt_price = Decimal(pool.sqrt_price_x96) / Q96
        liquidity = Decimal(pool.liquidity)
        step = PRICE_RATIO.sqrt()
        truncated = False
        if zero_for_one:
            target = sqrt_price * step
            if pool.ticks is None:
                swapped = liquidity * (1 / target - 1 / sqrt_price)
            else:
                swapped, truncated = walk_down(sqrt_price, liquidity, pool.tick, pool.ticks,
                                               pool.tick_range[0], target)
        else:
            target = sqrt_price / step
            if pool.ticks is None:
                swapped = liquidity * (target - sqrt_price)
            else:
                swapped, truncated = walk_up(sqrt_price, liquidity, pool.tick, pool.ticks,
                                             pool.tick_range[1], target)
        return swapped / gamma(pool.fee_bps), truncated


def amount_to_weth_wei(amount: Decimal, price: tuple[int, int]) -> int:
    """Token amount x (price_num / price_den) WETH-wei per token unit, floored."""
    with localcontext() as context:
        context.prec = PRECISION
        value = amount * Decimal(price[0]) / Decimal(price[1])
        return int(value.to_integral_value(rounding=ROUND_FLOOR))


def compute_depth(pool: Pool, prices: dict[str, tuple[int, int]]) -> None:
    """Set pool.depth_wei (and the V3 flags) for both swap directions."""
    if pool.model == MODEL_V2:
        amount0 = v2_depth_amount(pool.reserve0, pool.fee_bps)
        amount1 = v2_depth_amount(pool.reserve1, pool.fee_bps)
    else:
        amount0, truncated0 = v3_depth_amount(pool, True)
        amount1, truncated1 = v3_depth_amount(pool, False)
        truncated = [truncated0, truncated1]
        if pool.ticks is None:
            pool.depth_in_range_only = True
        else:
            pool.depth_truncated = truncated
    pool.depth_wei = [
        amount_to_weth_wei(amount0, prices[pool.token0]),
        amount_to_weth_wei(amount1, prices[pool.token1]),
    ]
