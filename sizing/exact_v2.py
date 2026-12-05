"""On-chain-exact check of a cycle made only of V2-style pools.

Uniswap V2 and SushiSwap pairs compute every swap with integer
getAmountOut (fetcher/v2math.py, bit-for-bit UniswapV2Library). The model
in sizing/compose.py has no rounding inside hops, so the real integer
profit at x is slightly lower. This module evaluates the real chain at
floor(x*) and its neighbours and keeps the best.

Why only a few neighbours: near x* the profit curve is flat. Its second
derivative there is P''(x*) = -2C / (B + C x*), of size below 2 / x*, so
moving the input by d wei changes the model profit by under d^2 / x* wei:
nothing, for d of a few wei and x* in the billions. What differs between
neighbours is only the rounding of the intermediate amounts.
"""

from fetcher.config import V2_FEE_BPS
from fetcher.v2math import get_amount_out
from sizing.compose import PIPS_PER_BPS, Hop

# floor(x*) - NEIGHBOURS .. floor(x*) + NEIGHBOURS are evaluated.
NEIGHBOURS = 2


def chain_output(hops: list[Hop], amount_in: int) -> int:
    """Amount of the start token after every hop, rounded down at each hop
    exactly as the pair contracts do."""
    amount = amount_in
    for hop in hops:
        amount = get_amount_out(amount, hop.reserve_in, hop.reserve_out)
    return amount


def check_v2_fees(hops: list[Hop]) -> None:
    """getAmountOut hard-codes the 0.3% fee; refuse anything else."""
    for hop in hops:
        if hop.model != "v2" or hop.fee_pips != V2_FEE_BPS * PIPS_PER_BPS:
            raise ValueError(f"not a 0.3% V2-style hop: pool {hop.pool}")


def integer_optimum(hops: list[Hop], x_floor: int) -> tuple[int, int]:
    """(best input, its profit in raw units) over floor(x*) +- NEIGHBOURS.
    Ties keep the smaller input."""
    check_v2_fees(hops)
    best_input = 0
    best_profit = None
    low = max(1, x_floor - NEIGHBOURS)
    for amount_in in range(low, x_floor + NEIGHBOURS + 1):
        profit = chain_output(hops, amount_in) - amount_in
        if best_profit is None or profit > best_profit:
            best_input = amount_in
            best_profit = profit
    return best_input, best_profit
