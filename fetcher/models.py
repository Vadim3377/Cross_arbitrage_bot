"""Plain data records passed between fetcher stages."""

from dataclasses import dataclass


@dataclass
class Token:
    address: str
    symbol: str
    decimals: int


@dataclass
class PairRef:
    """A pool that a factory says exists, before we have read its state."""

    address: str
    dex: str
    token_a: str
    token_b: str
    fee_bps: int


@dataclass
class Pool:
    """A pool with its on-chain state at the pinned block.

    reserve0/reserve1 define the swap curve the solver uses: real reserves for
    V2, virtual reserves for V3. balance0/balance1 are the tokens the pool
    actually holds, used only to judge how much liquidity it has. For V2 the
    two are the same thing. All amounts are Python ints, never floats.
    """

    address: str
    dex: str
    model: str
    token0: str
    token1: str
    reserve0: int
    reserve1: int
    balance0: int
    balance1: int
    fee_bps: int
    sqrt_price_x96: int | None = None
    liquidity: int | None = None
    tick: int | None = None
    value_weth_wei: int | None = None


def checked_token1(pool_address: str, token0: str, token_a: str, token_b: str) -> str:
    """Given a pool's token0, return its token1, checking the data is sane.

    Both V2 and V3 sort a pool's tokens by address. If token0 is not one of
    the tokens we asked the factory about, or is not the lower address,
    something is wrong with the data and we stop rather than guess.
    """
    if token0 == token_a:
        token1 = token_b
    elif token0 == token_b:
        token1 = token_a
    else:
        raise RuntimeError(f"{pool_address}: token0 {token0} is not one of its tokens")
    if int(token0, 16) > int(token1, 16):
        raise RuntimeError(f"{pool_address}: token0 is not the lower address")
    return token1
