"""Exact integer Uniswap V2 swap math, matching UniswapV2Library.

Python ints are arbitrary precision, so these results are bit-for-bit what the
on-chain library computes. That is what lets us verify the C++ solver's
answers exactly instead of trusting floating point.
"""

from fetcher.config import MODEL_V2, V2_FEE_BPS
from fetcher.models import Pool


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


def pool_amount_out(pool: Pool, token_in: str, amount_in: int) -> int:
    """Exact output of swapping token_in through one snapshot pool.

    Only V2 pools are accepted. The 997/1000 formula is V2's exact maths;
    applied to a V3 pool's virtual reserves it would use the wrong fee and
    ignore tick crossings, so V3 results must come from the on-chain quoter.
    """
    if pool.model != MODEL_V2:
        raise ValueError(f"exact maths for model {pool.model!r} is not implemented")
    if pool.fee_bps != V2_FEE_BPS:
        raise ValueError(f"V2 maths assumes {V2_FEE_BPS} bps, pool has {pool.fee_bps}")
    if token_in == pool.token0:
        return get_amount_out(amount_in, pool.reserve0, pool.reserve1)
    if token_in == pool.token1:
        return get_amount_out(amount_in, pool.reserve1, pool.reserve0)
    raise ValueError(f"{token_in} is not in pool {pool.address}")
