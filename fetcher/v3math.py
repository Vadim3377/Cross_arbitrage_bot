"""Uniswap V3 pools expressed as V2-style virtual reserves.

Inside one tick range a V3 pool behaves exactly like a V2 pool whose
reserves are
    x_virtual = L / sqrtP      (token0)
    y_virtual = L * sqrtP      (token1)
where sqrtP = sqrtPriceX96 / 2**96. Using those virtual reserves lets the
solver treat every pool with the same constant-product edge model.

The approximation is valid only while a trade stays inside the current tick
range. A large trade that crosses a tick boundary meets different liquidity,
so its real output differs from what the virtual reserves predict. Such
trades must be re-checked with exact V3 maths (the on-chain quoter).
"""

Q96 = 2**96


def virtual_reserves(liquidity: int, sqrt_price_x96: int) -> tuple[int, int]:
    """(virtual_reserve0, virtual_reserve1), rounded down, as Python ints.

    Rounding down never overstates what the pool can pay out.
    """
    if liquidity < 0:
        raise ValueError("liquidity must be non-negative")
    if sqrt_price_x96 <= 0:
        raise ValueError("sqrt_price_x96 must be positive (pool not initialised?)")
    virtual_reserve0 = liquidity * Q96 // sqrt_price_x96
    virtual_reserve1 = liquidity * sqrt_price_x96 // Q96
    return virtual_reserve0, virtual_reserve1


# --- Tick bitmap --------------------------------------------------------------
#
# A V3 pool marks which ticks are initialized (have liquidity starting or
# ending there) in a bitmap. Only multiples of tickSpacing can be
# initialized, so the bitmap indexes "compressed" ticks: tick / tickSpacing.
# Compressed tick c lives in 256-bit word c >> 8, at bit c & 255.

BITS_PER_WORD = 256


def compressed_tick(tick: int, tick_spacing: int) -> int:
    """tick / tickSpacing rounded toward minus infinity, as TickBitmap does.

    Python's // already floors (-5 // 2 == -3), matching Solidity's
    "divide, then subtract one if negative with a remainder".
    """
    return tick // tick_spacing


def word_of(compressed: int) -> int:
    """Bitmap word holding a compressed tick. >> on a negative Python int
    shifts arithmetically, like int24 >> 8 in Solidity."""
    return compressed >> 8


def words_around(tick: int, tick_spacing: int, each_side: int) -> list[int]:
    """The current tick's word and `each_side` words on either side."""
    center = word_of(compressed_tick(tick, tick_spacing))
    words = []
    for word in range(center - each_side, center + each_side + 1):
        words.append(word)
    return words


def initialized_ticks_in_word(word: int, bitmap: int, tick_spacing: int) -> list[int]:
    """Real tick indices of the set bits in one bitmap word, ascending."""
    ticks = []
    for bit in range(BITS_PER_WORD):
        if (bitmap >> bit) & 1:
            ticks.append((word * BITS_PER_WORD + bit) * tick_spacing)
    return ticks


def covered_tick_range(words: list[int], tick_spacing: int) -> tuple[int, int]:
    """Lowest and highest tick whose initialized state the given words reveal.

    Between these two ticks we know every liquidity change, so a price walk
    inside the range is exact; beyond it we would be guessing.
    """
    lowest_word = min(words)
    highest_word = max(words)
    lowest = lowest_word * BITS_PER_WORD * tick_spacing
    highest = (highest_word * BITS_PER_WORD + BITS_PER_WORD - 1) * tick_spacing
    return lowest, highest
