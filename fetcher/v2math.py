"""Exact integer Uniswap V2 swap math, matching UniswapV2Library.

Python ints are arbitrary precision, so these results are bit-for-bit what the
on-chain library computes. That is what lets us verify the C++ solver's
answers exactly instead of trusting floating point.
"""


def get_amount_out(amount_in: int, reserve_in: int, reserve_out: int) -> int:
    """Output of one V2 swap with the 0.3% fee, rounded down like Solidity.

    Mirrors UniswapV2Library.getAmountOut. The library reverts on zero input;
    we return 0 instead so callers can probe the curve at the origin.
    """
    if amount_in < 0:
        raise ValueError("amount_in must be non-negative")
    if reserve_in <= 0 or reserve_out <= 0:
        raise ValueError("reserves must be positive")
    amount_in_with_fee = amount_in * 997
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * 1000 + amount_in_with_fee
    return numerator // denominator


def get_amounts_out(amount_in: int, hops: list[tuple[int, int]]) -> list[int]:
    """Amounts after each hop of a path, starting with amount_in.

    Each hop is (reserve_in, reserve_out) in the direction of travel. Returning
    every intermediate amount (like UniswapV2Library.getAmountsOut) makes a
    path's result easy to inspect hop by hop.
    """
    amounts = [amount_in]
    current = amount_in
    for reserve_in, reserve_out in hops:
        current = get_amount_out(current, reserve_in, reserve_out)
        amounts.append(current)
    return amounts
