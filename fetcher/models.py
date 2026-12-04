"""Plain data records passed between fetcher stages."""

from dataclasses import dataclass


@dataclass
class Token:
    address: str
    symbol: str
    decimals: int


@dataclass
class PairRef:
    """A pair that a factory says exists, before we have read its state."""

    address: str
    dex: str
    token_a: str
    token_b: str


@dataclass
class Pool:
    """A pair with its on-chain state at the pinned block.

    Reserves are Python ints (never floats) so later math stays exact.
    """

    address: str
    dex: str
    token0: str
    token1: str
    reserve0: int
    reserve1: int
    fee_bps: int
