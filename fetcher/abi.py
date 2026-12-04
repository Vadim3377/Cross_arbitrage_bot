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
        return data.rstrip(b"\x00").decode("utf-8")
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
