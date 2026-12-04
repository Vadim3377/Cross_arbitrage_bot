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
