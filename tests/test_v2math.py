import pytest

from fetcher.v2math import get_amount_out, get_amounts_out


def test_known_value_small_numbers():
    # 1000 * 997 * 10000 = 9_970_000_000
    # 10000 * 1000 + 1000 * 997 = 10_997_000
    # 9_970_000_000 // 10_997_000 = 906   (906.61... rounded down)
    assert get_amount_out(1000, 10_000, 10_000) == 906


def test_known_value_eth_usdc_scale():
    # 1 WETH into a pool of 100 WETH / 200_000 USDC (6 decimals).
    # numerator   = 10**18 * 997 * 2 * 10**11 = 1_994 * 10**29
    # denominator = 100 * 10**18 * 1000 + 997 * 10**18 = 100_997 * 10**18
    # 1_994 * 10**29 // (100_997 * 10**18) = 1_994 * 10**11 // 100_997
    assert get_amount_out(10**18, 100 * 10**18, 200_000 * 10**6) == 1_994 * 10**11 // 100_997
    assert get_amount_out(10**18, 100 * 10**18, 200_000 * 10**6) == 1_974_316_068


def test_zero_input_gives_zero_output():
    assert get_amount_out(0, 10_000, 10_000) == 0


def test_rejects_bad_inputs():
    with pytest.raises(ValueError):
        get_amount_out(-1, 10_000, 10_000)
    with pytest.raises(ValueError):
        get_amount_out(1, 0, 10_000)
    with pytest.raises(ValueError):
        get_amount_out(1, 10_000, 0)


def test_monotonic_in_amount_in():
    previous = 0
    for amount_in in range(0, 50_000, 7):
        amount_out = get_amount_out(amount_in, 10_000, 30_000)
        assert amount_out >= previous
        previous = amount_out


def test_output_never_reaches_reserve():
    assert get_amount_out(10**30, 10_000, 10_000) < 10_000


def test_amounts_out_chains_hops():
    # Hop 1: 1000 -> 906 (see test_known_value_small_numbers).
    # Hop 2: 906 * 997 * 10000 = 9_032_820_000
    #        10000 * 1000 + 906 * 997 = 10_903_282
    #        9_032_820_000 // 10_903_282 = 828
    assert get_amounts_out(1000, [(10_000, 10_000), (10_000, 10_000)]) == [1000, 906, 828]


def test_amounts_out_with_no_hops_returns_input():
    assert get_amounts_out(123, []) == [123]
