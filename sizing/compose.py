"""Optimal input for a cycle of constant-product swaps, in exact integers.

One hop. A constant-product pool with reserves (R_in, R_out) and fee f
(gamma = 1 - f) turns x into

    out(x) = gamma * x * R_out / (R_in + gamma * x)

which has the form F(x) = A*x / (B + C*x). With fees in pips (millionths,
FEE_DENOMINATOR) every coefficient is an integer:

    A = (1e6 - fee_pips) * R_out,  B = 1e6 * R_in,  C = 1e6 - fee_pips.

Composition. Feeding F(x) = A x / (B + C x) into a next hop g(y) = a y / (b + c y):

    g(F(x)) = a A x / (B + C x)  /  (b + c A x / (B + C x))
            = (a A) x / (b B + (b C + c A) x)

so the composed map has the same form, with A' = aA, B' = bB, C' = bC + cA.
Starting from the identity (A, B, C) = (1, 1, 0) and folding in every hop
gives one F for the whole cycle (start token in, start token out).

Optimum. Profit P(x) = F(x) - x. F'(x) = A B / (B + C x)^2, so P'(x) = 0 at

    B + C x* = sqrt(A B),  x* = (sqrt(A B) - B) / C,

and, substituting, P(x*) = x* (sqrt(A/B) - 1) = (sqrt(A) - sqrt(B))^2 / C.
P is concave for x > 0 (F'' < 0), so this is the maximum. A trade is
profitable at all only if F'(0) = A / B > 1, i.e. A > B: the product of
gamma * R_out / R_in over the hops exceeds 1, which is exactly a negative
cycle weight sum (README, How it works).

This is the model for every hop: exact for V2 pools at marginal size up to
rounding (sizing/exact_v2.py checks it on-chain-exactly), and for V3 pools
valid only while the trade stays inside the current tick range
(sizing/v3range.py checks that).
"""

from dataclasses import dataclass
from fractions import Fraction
from math import isqrt

FEE_DENOMINATOR = 1_000_000  # pips: fee_bps * 100
PIPS_PER_BPS = 100


@dataclass(frozen=True)
class Hop:
    """One swap direction through one pool, as the sizing needs it."""
    pool: int            # index into snapshot["pools"]
    direction: int       # 0: token0 -> token1, 1: token1 -> token0
    reserve_in: int
    reserve_out: int
    fee_pips: int
    model: str           # "v2" or "v3_virtual"


@dataclass(frozen=True)
class Mobius:
    """F(x) = A x / (B + C x)."""
    a: int
    b: int
    c: int


IDENTITY = Mobius(1, 1, 0)


def hop_map(hop: Hop) -> Mobius:
    keep = FEE_DENOMINATOR - hop.fee_pips
    return Mobius(keep * hop.reserve_out, FEE_DENOMINATOR * hop.reserve_in, keep)


def then(first: Mobius, second: Mobius) -> Mobius:
    """second(first(x)), by the composition rule in the module docstring."""
    return Mobius(second.a * first.a, second.b * first.b, second.b * first.c + second.c * first.a)


def compose(hops: list[Hop]) -> Mobius:
    composed = IDENTITY
    for hop in hops:
        composed = then(composed, hop_map(hop))
    return composed


def is_profitable(f: Mobius) -> bool:
    """A > B: the first unit in comes back as more than one unit."""
    return f.a > f.b


def optimal_input_floor(f: Mobius) -> int:
    """floor of x* = (sqrt(A B) - B) / C, in raw units of the start token.
    0 when the cycle is not profitable. isqrt is the exact floor of the
    square root, so the result is floor(x*) or one below it."""
    if not is_profitable(f):
        return 0
    return (isqrt(f.a * f.b) - f.b) // f.c


def output_exact(f: Mobius, amount_in: int) -> Fraction:
    """F(x) as an exact fraction (no rounding inside hops)."""
    return Fraction(f.a * amount_in, f.b + f.c * amount_in)


def model_profit(f: Mobius, amount_in: int) -> Fraction:
    return output_exact(f, amount_in) - amount_in
