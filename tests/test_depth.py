"""Depth metric: V2 closed form vs numeric search, V3 tick walk on a hand-built pool."""

from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

from fetcher.depth import (
    PRICE_RATIO,
    amount_to_weth_wei,
    gamma,
    sqrt_price_at_tick,
    v2_depth_amount,
    v3_depth_amount,
)
from fetcher.models import Pool
from fetcher.v3math import (
    compressed_tick,
    covered_tick_range,
    initialized_ticks_in_word,
    word_of,
    words_around,
)

RELATIVE_TOLERANCE = Fraction(1, 10**9)


# --- V2 ------------------------------------------------------------------------

def v2_price_ratio_after(amount_in: Fraction, reserve_in: int, reserve_out: int, fee_bps: int) -> Fraction:
    """Simulate the swap directly: marginal rate after / marginal rate before."""
    g = 1 - Fraction(fee_bps, 10000)
    output = g * amount_in * reserve_out / (reserve_in + g * amount_in)
    new_in = reserve_in + amount_in
    new_out = reserve_out - output
    return (g * new_out / new_in) / (g * Fraction(reserve_out, reserve_in))


def v2_depth_by_bisection(reserve_in: int, reserve_out: int, fee_bps: int) -> Fraction:
    """Brute force: bisect on the input until the price has moved 1%."""
    target = Fraction(99, 100)
    low = Fraction(0)
    high = Fraction(reserve_in)
    for _ in range(200):
        middle = (low + high) / 2
        if v2_price_ratio_after(middle, reserve_in, reserve_out, fee_bps) > target:
            low = middle
        else:
            high = middle
    return (low + high) / 2


@pytest.mark.parametrize(
    "reserve_in, reserve_out, fee_bps",
    [
        (10**18, 3 * 10**21, 30),
        (5 * 10**12, 10**30, 30),
        (123_456_789, 987_654_321, 30),
        (10**24, 10**6, 1),
        (10**20, 10**20, 100),
    ],
)
def test_v2_closed_form_matches_numeric_search(reserve_in: int, reserve_out: int, fee_bps: int):
    closed = Fraction(v2_depth_amount(reserve_in, fee_bps))
    searched = v2_depth_by_bisection(reserve_in, reserve_out, fee_bps)
    assert abs(closed - searched) / searched < RELATIVE_TOLERANCE


def test_v2_depth_is_proportional_to_reserve():
    single = v2_depth_amount(10**18, 30)
    double = v2_depth_amount(2 * 10**18, 30)
    # -(1+g) + sqrt(...) cancels about 30 of the 60 digits, hence 1e-25.
    assert abs(double - 2 * single) < Decimal("1e-25") * double


# --- V3 ------------------------------------------------------------------------

L0 = 10**18
NET_AT_MINUS_30 = 3 * 10**17
NET_AT_MINUS_60 = 4 * 10**17
NET_AT_PLUS_40 = -2 * 10**17


def hand_built_pool(ticks, tick_range) -> Pool:
    """Price exactly 1 (tick 0), liquidity 1e18, 0.05% fee.

    Ticks at -30 and -60 both lie between the start (tick 0) and the 1%
    target (about tick -100.5), so selling token0 crosses both. Moving
    down, crossing t subtracts liquidityNet(t):
        below -30: 1e18 - 3e17 = 7e17
        below -60: 7e17 - 4e17 = 3e17
    """
    return Pool(
        address="0xpool", dex="uniswap_v3", model="v3_virtual",
        token0="0xa", token1="0xb",
        reserve0=L0, reserve1=L0, balance0=L0, balance1=L0,
        fee_bps=5, sqrt_price_x96=2**96, liquidity=L0, tick=0, tick_spacing=10,
        ticks=ticks, tick_range=tick_range,
    )


TICKS = [(-60, NET_AT_MINUS_60), (-30, NET_AT_MINUS_30), (40, NET_AT_PLUS_40)]
WIDE_RANGE = (-2560, 2550)


def expected_down_with_two_crossings() -> Decimal:
    """Written out segment by segment: amount0 = L * (1/s_end - 1/s_start)."""
    with localcontext() as context:
        context.prec = 60
        s_start = Decimal(1)
        s_30 = sqrt_price_at_tick(-30)
        s_60 = sqrt_price_at_tick(-60)
        s_target = PRICE_RATIO.sqrt()
        segment1 = Decimal(L0) * (1 / s_30 - 1 / s_start)
        segment2 = Decimal(L0 - NET_AT_MINUS_30) * (1 / s_60 - 1 / s_30)
        segment3 = Decimal(L0 - NET_AT_MINUS_30 - NET_AT_MINUS_60) * (1 / s_target - 1 / s_60)
        return (segment1 + segment2 + segment3) / gamma(5)


def test_v3_walk_down_crosses_two_ticks():
    amount, truncated = v3_depth_amount(hand_built_pool(TICKS, WIDE_RANGE), True)
    assert truncated is False
    assert abs(amount - expected_down_with_two_crossings()) < Decimal("1e-30") * amount


def test_v3_crossings_change_the_answer():
    """Same pool with no initialized ticks: liquidity stays 1e18 all the way,
    so the depth is larger than with liquidity dropping at -30 and -60."""
    with_ticks, _ = v3_depth_amount(hand_built_pool(TICKS, WIDE_RANGE), True)
    without_ticks, _ = v3_depth_amount(hand_built_pool([], WIDE_RANGE), True)
    assert without_ticks > with_ticks


def test_v3_walk_up_crosses_one_tick():
    """Selling token1 raises the price to 1/0.99 (about tick +100.5),
    crossing +40 where liquidity changes by liquidityNet = -2e17."""
    with localcontext() as context:
        context.prec = 60
        s_40 = sqrt_price_at_tick(40)
        s_target = 1 / PRICE_RATIO.sqrt()
        expected = (Decimal(L0) * (s_40 - 1) + Decimal(L0 + NET_AT_PLUS_40) * (s_target - s_40)) / gamma(5)
    amount, truncated = v3_depth_amount(hand_built_pool(TICKS, WIDE_RANGE), False)
    assert truncated is False
    assert abs(amount - expected) < Decimal("1e-30") * amount


def test_v3_truncates_at_edge_of_known_ticks():
    """Known ticks only reach down to -50, short of the target: stop there.
    (Real tick data never contains ticks outside its covered range, so the
    tick at -60 is left out here.)"""
    ticks_inside_range = [(-30, NET_AT_MINUS_30), (40, NET_AT_PLUS_40)]
    amount, truncated = v3_depth_amount(hand_built_pool(ticks_inside_range, (-50, 50)), True)
    with localcontext() as context:
        context.prec = 60
        s_30 = sqrt_price_at_tick(-30)
        s_50 = sqrt_price_at_tick(-50)
        expected = (Decimal(L0) * (1 / s_30 - 1) + Decimal(L0 - NET_AT_MINUS_30) * (1 / s_50 - 1 / s_30)) / gamma(5)
    assert truncated is True
    assert abs(amount - expected) < Decimal("1e-30") * amount


def test_v3_in_range_only_uses_current_liquidity():
    pool = hand_built_pool(None, None)
    amount, truncated = v3_depth_amount(pool, True)
    with localcontext() as context:
        context.prec = 60
        expected = Decimal(L0) * (1 / PRICE_RATIO.sqrt() - 1) / gamma(5)
    assert truncated is False
    assert abs(amount - expected) < Decimal("1e-30") * amount


def test_amount_to_weth_wei_floors():
    assert amount_to_weth_wei(Decimal("2.9"), (1, 1)) == 2
    assert amount_to_weth_wei(Decimal(10**6), (3 * 10**18, 10**6)) == 3 * 10**18


# --- Tick bitmap arithmetic ----------------------------------------------------

def test_compressed_tick_rounds_toward_minus_infinity():
    assert compressed_tick(-5, 2) == -3
    assert compressed_tick(5, 2) == 2
    assert compressed_tick(-60, 60) == -1


def test_word_of_negative_ticks():
    assert word_of(-1) == -1
    assert word_of(-256) == -1
    assert word_of(-257) == -2
    assert word_of(255) == 0


def test_initialized_ticks_in_word():
    bitmap = (1 << 0) | (1 << 255)
    assert initialized_ticks_in_word(-1, bitmap, 60) == [-256 * 60, -60]


def test_words_and_covered_range():
    words = words_around(0, 60, 3)
    assert words == [-3, -2, -1, 0, 1, 2, 3]
    assert covered_tick_range(words, 60) == (-3 * 256 * 60, (3 * 256 + 255) * 60)
