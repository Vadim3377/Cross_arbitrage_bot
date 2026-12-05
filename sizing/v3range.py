"""Does the sized trade stay inside each V3 pool's current tick range?

A V3 pool is modelled as a constant-product pool with virtual reserves
(R0 = L / sqrtP, R1 = L * sqrtP). That model is exact only while the
price stays between the initialized ticks on either side of the current
tick, where L is constant. Past one, L changes and the model is wrong.

For a hop that receives `amount_in` (fee gamma):
  token0 in (price falls): R0' = R0 + gamma * amount_in, and sqrtP' = sqrtP * R0 / R0'
  token1 in (price rises): R1' = R1 + gamma * amount_in, and sqrtP' = sqrtP * R1' / R1
Boundaries, as in fetcher/depth.py: moving down, the highest initialized tick
at or below the current tick; moving up, the lowest initialized tick above it.

Status per hop:
  within_range      sqrtP' stays at or inside the boundary
  exceeds_range     sqrtP' passes the boundary
  beyond_tick_data  no initialized tick in the fetched words on that side, and
                    sqrtP' leaves the fetched range: unknown, treat as unsafe
  no_tick_data      the pool's ticks were not fetched (pools under 1 WETH)
"""

from decimal import Decimal, localcontext
from fractions import Fraction

from fetcher.depth import sqrt_price_at_tick
from sizing.compose import FEE_DENOMINATOR, Hop

PRECISION = 60
Q96 = 2 ** 96


def boundary_tick(pool: dict, zero_for_one: bool) -> int | None:
    """Nearest initialized tick in the direction of travel, or None."""
    current = pool["tick"]
    found = None
    for entry in pool["ticks"]:
        tick = int(entry[0])
        if zero_for_one and tick <= current:
            found = tick
        if not zero_for_one and tick > current and found is None:
            found = tick
    return found


def price_after(pool: dict, hop: Hop, amount_in: Fraction) -> Decimal:
    """sqrtP after the trade, in the virtual-reserve model."""
    with localcontext() as context:
        context.prec = PRECISION
        sqrt_price = Decimal(pool["sqrt_price_x96"]) / Q96
        added = amount_in * (FEE_DENOMINATOR - hop.fee_pips) / FEE_DENOMINATOR
        grown = Decimal(added.numerator) / Decimal(added.denominator) + hop.reserve_in
        if hop.direction == 0:
            return sqrt_price * hop.reserve_in / grown
        return sqrt_price * grown / hop.reserve_in


def hop_status(pool: dict, hop: Hop, amount_in: Fraction) -> str:
    if "ticks" not in pool:
        return "no_tick_data"
    zero_for_one = hop.direction == 0
    after = price_after(pool, hop, amount_in)
    tick = boundary_tick(pool, zero_for_one)
    if tick is None:
        return beyond_data_status(pool, zero_for_one, after)
    limit = sqrt_price_at_tick(tick)
    if zero_for_one and after < limit:
        return "exceeds_range"
    if not zero_for_one and after > limit:
        return "exceeds_range"
    return "within_range"


def beyond_data_status(pool: dict, zero_for_one: bool, after: Decimal) -> str:
    """No initialized tick on this side within the fetched words: the range
    is at least the fetched range, so the trade is safe only if it stays
    inside that."""
    low, high = pool["tick_range_covered"]
    if zero_for_one and after < sqrt_price_at_tick(low):
        return "beyond_tick_data"
    if not zero_for_one and after > sqrt_price_at_tick(high):
        return "beyond_tick_data"
    return "within_range"
