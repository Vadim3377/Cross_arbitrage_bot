"""Plain data records passed between fetcher stages."""

from dataclasses import dataclass


@dataclass
class Token:
    address: str
    symbol: str
    decimals: int


@dataclass
class PairRef:
    """A pool that a factory says exists, before we have read its state.

    token0 < token1 by address: both V2 and V3 factories sort a pool's tokens
    this way, and PairCreated/PoolCreated report them in that order.
    """

    address: str
    dex: str
    token0: str
    token1: str
    fee_bps: int


@dataclass
class Pool:
    """A pool with its on-chain state at the pinned block.

    reserve0/reserve1 define the swap curve the solver uses: real reserves for
    V2, virtual reserves for V3. balance0/balance1 are the tokens the pool
    actually holds, used to judge how much liquidity it has. For V2 the two
    are the same thing. All amounts are Python ints, never floats.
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
    tick_spacing: int | None = None
    value_weth_wei: int | None = None
    # V3 only, when tick data was fetched: (tick, liquidityNet) ascending,
    # and the tick range the fetched bitmap words cover.
    ticks: list[tuple[int, int]] | None = None
    tick_range: tuple[int, int] | None = None
    # Per direction: [token0 -> token1, token1 -> token0].
    depth_wei: list[int] | None = None
    depth_truncated: list[bool] | None = None
    depth_in_range_only: bool = False
    # Unix time of the pool's last state change (fetcher/staleness.py):
    # V2 blockTimestampLast, V3 the latest oracle observation's blockTimestamp.
    last_update_ts: int | None = None
    observation_index: int | None = None


def sorted_pair(token_a: str, token_b: str) -> tuple[str, str]:
    """(token0, token1) as the factories order them: lower address first."""
    if int(token_a, 16) < int(token_b, 16):
        return token_a, token_b
    return token_b, token_a
