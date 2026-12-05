"""Minimal ABI knowledge: only the functions the fetcher calls.

We encode calldata by hand (selector + eth_abi encoding) instead of building
web3 Contract objects, because every call goes through Multicall3 anyway and
this keeps each call's bytes visible and easy to explain.
"""

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

ERC20_SYMBOL = "symbol()"
ERC20_DECIMALS = "decimals()"

FACTORY_ALL_PAIRS_LENGTH = "allPairsLength()"
FACTORY_GET_PAIR = "getPair(address,address)"

PAIR_TOKEN0 = "token0()"
PAIR_GET_RESERVES = "getReserves()"

ERC20_BALANCE_OF = "balanceOf(address)"

V3_FACTORY_GET_POOL = "getPool(address,address,uint24)"
V3_FACTORY_FEE_AMOUNT_TICK_SPACING = "feeAmountTickSpacing(uint24)"

V3_POOL_SLOT0 = "slot0()"
V3_POOL_LIQUIDITY = "liquidity()"
V3_POOL_FEE = "fee()"
V3_POOL_TICK_SPACING = "tickSpacing()"
V3_POOL_TICK_BITMAP = "tickBitmap(int16)"
V3_POOL_TICKS = "ticks(int24)"
V3_POOL_OBSERVATIONS = "observations(uint256)"
# blockTimestamp, tickCumulative, secondsPerLiquidityCumulativeX128, initialized.
V3_OBSERVATION_TYPES = ["uint32", "int56", "uint160", "bool"]
V3_SLOT0_TYPES = ["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"]
# liquidityGross, liquidityNet, then oracle/fee-growth fields we do not use.
V3_TICKS_TYPES = ["uint128", "int128", "uint256", "uint256", "int56", "uint160", "uint32", "bool"]

# Events emitted by the factories when a pool is created. Indexed arguments
# (the two tokens, and the V3 fee) are in the log's topics; the rest in data.
V2_PAIR_CREATED_EVENT = "PairCreated(address,address,address,uint256)"
V3_POOL_CREATED_EVENT = "PoolCreated(address,address,uint24,int24,address)"

MULTICALL3_AGGREGATE3 = "aggregate3((address,bool,bytes)[])"
AGGREGATE3_INPUT_TYPE = "(address,bool,bytes)[]"
AGGREGATE3_OUTPUT_TYPE = "(bool,bytes)[]"

# A bytes32 return value is exactly one 32-byte word. A dynamic `string`
# return is at least two words (offset + length), so length tells them apart.
BYTES32_RETURN_LENGTH = 32


def selector(signature: str) -> bytes:
    """First 4 bytes of keccak256(signature): how the EVM picks a function."""
    return keccak(text=signature)[:4]


def encode_call(signature: str, arg_types: list[str], args: list) -> bytes:
    """Calldata for one function call: selector followed by encoded arguments."""
    return selector(signature) + encode(arg_types, args)


def decode_symbol(data: bytes) -> str:
    """Decode symbol() output, handling both `string` and legacy `bytes32`.

    Old tokens such as MKR declare symbol() as bytes32, so the standard string
    decoder fails on them. We decode them explicitly instead of dropping them,
    because MKR is a liquid token we want in the graph.
    """
    if len(data) == BYTES32_RETURN_LENGTH:
        return data.rstrip(b"\x00").decode("utf-8", errors="replace")
    return decode(["string"], data)[0]


def decode_uint(data: bytes) -> int:
    """Decode a single uint return value (decimals, allPairsLength)."""
    return decode(["uint256"], data)[0]


def decode_address(data: bytes) -> str:
    """Decode a single address return value (getPair, token0).

    Checksummed so it compares equal to the checksummed addresses in config.
    """
    return to_checksum_address(decode(["address"], data)[0])


def decode_reserves(data: bytes) -> tuple[int, int]:
    """Decode getReserves() and keep only the two reserves.

    The third value, blockTimestampLast, is only needed for the TWAP oracle.
    """
    reserve0, reserve1, _timestamp = decode(["uint112", "uint112", "uint32"], data)
    return reserve0, reserve1


def decode_reserves_and_timestamp(data: bytes) -> tuple[int, int, int]:
    """Decode getReserves() in full: (reserve0, reserve1, blockTimestampLast).

    blockTimestampLast is the time of the last block in which the pair's
    reserves changed (swap, mint, burn, sync), mod 2**32.
    """
    reserve0, reserve1, timestamp = decode(["uint112", "uint112", "uint32"], data)
    return reserve0, reserve1, timestamp


def decode_int(data: bytes) -> int:
    """Decode a single signed int return value (feeAmountTickSpacing)."""
    return decode(["int256"], data)[0]


def event_topic(signature: str) -> str:
    """topic0 of an event: keccak256 of its signature, as 0x-prefixed hex."""
    return "0x" + keccak(text=signature).hex()


def address_from_topic(topic: bytes) -> str:
    """An indexed address is stored right-aligned in a 32-byte topic."""
    return to_checksum_address(topic[12:])


def decode_pair_created_data(data: bytes) -> tuple[str, int]:
    """PairCreated data: (pair address, allPairsLength after this pair)."""
    pair, index = decode(["address", "uint256"], data)
    return to_checksum_address(pair), index


def decode_pool_created_data(data: bytes) -> tuple[int, str]:
    """PoolCreated data: (tickSpacing, pool address)."""
    tick_spacing, pool = decode(["int24", "address"], data)
    return tick_spacing, to_checksum_address(pool)


def decode_tick_info(data: bytes) -> tuple[int, int]:
    """ticks(t): keep (liquidityGross, liquidityNet)."""
    values = decode(V3_TICKS_TYPES, data)
    return values[0], values[1]


def decode_slot0(data: bytes) -> tuple[int, int]:
    """Decode V3 slot0() and keep only sqrtPriceX96 and the current tick.

    The other fields (oracle indices, protocol fee, reentrancy lock) do not
    affect the price.
    """
    values = decode(V3_SLOT0_TYPES, data)
    sqrt_price_x96 = values[0]
    tick = values[1]
    return sqrt_price_x96, tick


def decode_slot0_observation_index(data: bytes) -> int:
    """slot0()'s observationIndex: the slot of the pool's latest oracle observation."""
    return decode(V3_SLOT0_TYPES, data)[2]


def decode_observation_timestamp(data: bytes) -> int:
    """observations(i): keep blockTimestamp."""
    return decode(V3_OBSERVATION_TYPES, data)[0]
