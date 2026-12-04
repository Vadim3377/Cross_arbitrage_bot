"""Token metadata: symbol() and decimals().

Two modes. The whitelist is checked strictly: its addresses were typed by
hand, so any mismatch stops the run. In full mode tokens come from on-chain
events and many are odd (bytes32 symbols, reverting symbol()), so problems
are recorded instead of fatal.

Full mode keeps a cache (data/cache/tokens.json, not committed): a token's
symbol and decimals are fixed when it is deployed, so each token only needs
reading once. Tokens whose decimals() failed are not cached and are tried
again next run.
"""

import json
import logging
from pathlib import Path

from web3 import Web3

from fetcher import abi
from fetcher.config import TOKEN_WHITELIST
from fetcher.logs import replace_with_retry
from fetcher.models import Token
from fetcher.multicall import Call, MulticallClient

logger = logging.getLogger(__name__)

UNKNOWN_SYMBOL = "UNKNOWN"
DROP_DECIMALS_FAILED = "decimals() failed"


def metadata_calls(addresses: list[str]) -> list[Call]:
    calls: list[Call] = []
    for address in addresses:
        calls.append(Call(address, abi.encode_call(abi.ERC20_SYMBOL, [], [])))
        calls.append(Call(address, abi.encode_call(abi.ERC20_DECIMALS, [], [])))
    return calls


def verify_whitelist(client: MulticallClient) -> list[Token]:
    """Check every whitelisted address on-chain; raise if any is wrong.

    We collect every problem before raising so a single run shows all of them.
    """
    symbols = list(TOKEN_WHITELIST.keys())
    addresses = []
    for symbol in symbols:
        addresses.append(TOKEN_WHITELIST[symbol])
    results = client.run(metadata_calls(addresses))

    problems: list[str] = []
    tokens: list[Token] = []
    for index, expected_symbol in enumerate(symbols):
        address = addresses[index]
        symbol_result = results[2 * index]
        decimals_result = results[2 * index + 1]

        if not Web3.is_checksum_address(address):
            problems.append(f"{expected_symbol}: {address} has a bad checksum (typo?)")
            continue
        if not symbol_result.success or len(symbol_result.data) == 0:
            problems.append(f"{expected_symbol}: symbol() call failed at {address}")
            continue
        if not decimals_result.success or len(decimals_result.data) == 0:
            problems.append(f"{expected_symbol}: decimals() call failed at {address}")
            continue

        actual_symbol = abi.decode_symbol(symbol_result.data)
        if actual_symbol != expected_symbol:
            problems.append(f"{expected_symbol}: on-chain symbol at {address} is {actual_symbol!r}")
            continue
        decimals = abi.decode_uint(decimals_result.data)
        tokens.append(Token(address=address, symbol=actual_symbol, decimals=decimals))

    if problems:
        raise RuntimeError("token verification failed:\n  " + "\n  ".join(problems))
    return tokens


def read_symbol(data: bytes, succeeded: bool) -> str:
    """symbol() as text; "UNKNOWN" if it reverted or returned garbage.

    Handles both the standard `string` return and legacy `bytes32` (MKR).
    """
    if not succeeded or len(data) == 0:
        return UNKNOWN_SYMBOL
    try:
        symbol = abi.decode_symbol(data)
    except Exception:
        return UNKNOWN_SYMBOL
    if symbol == "":
        return UNKNOWN_SYMBOL
    return symbol


def fetch_metadata(client: MulticallClient, addresses: list[str]) -> tuple[dict[str, Token], dict[str, str]]:
    """Symbol and decimals for each address.

    A token without readable decimals() is dropped (its amounts could not be
    shown in human units); the second result gives the reason per address.
    """
    results = client.run(metadata_calls(addresses))
    tokens: dict[str, Token] = {}
    failed: dict[str, str] = {}
    for index, address in enumerate(addresses):
        symbol_result = results[2 * index]
        decimals_result = results[2 * index + 1]
        if not decimals_result.success or len(decimals_result.data) == 0:
            failed[address] = DROP_DECIMALS_FAILED
            continue
        try:
            decimals = abi.decode_uint(decimals_result.data)
        except Exception:
            failed[address] = DROP_DECIMALS_FAILED
            continue
        if decimals > 255:
            failed[address] = DROP_DECIMALS_FAILED
            continue
        symbol = read_symbol(symbol_result.data, symbol_result.success)
        tokens[address] = Token(address=address, symbol=symbol, decimals=decimals)
    logger.info("token metadata: %d ok, %d dropped", len(tokens), len(failed))
    return tokens, failed


def load_token_cache(path: Path) -> dict[str, Token]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as file:
        entries = json.load(file)
    tokens: dict[str, Token] = {}
    for address, entry in entries.items():
        tokens[address] = Token(address=address, symbol=entry["symbol"], decimals=entry["decimals"])
    return tokens


def save_token_cache(path: Path, tokens: dict[str, Token]) -> None:
    """Written to a temporary file and renamed, so a crash never leaves half a cache."""
    entries = {}
    for address in sorted(tokens):
        token = tokens[address]
        entries[address] = {"symbol": token.symbol, "decimals": token.decimals}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(entries, file)
    replace_with_retry(temporary, path)


def cached_metadata(
    client: MulticallClient, addresses: list[str], cache_path: Path, read_all: bool
) -> tuple[dict[str, Token], dict[str, str], dict[str, int]]:
    """fetch_metadata, but only for tokens not in the cache (all of them if
    read_all). Returns tokens, failures, and counts for the meta file."""
    cache = load_token_cache(cache_path)
    if read_all:
        cache = {}
    tokens: dict[str, Token] = {}
    missing: list[str] = []
    for address in addresses:
        if address in cache:
            tokens[address] = cache[address]
        else:
            missing.append(address)
    fetched, failed = fetch_metadata(client, missing)
    tokens.update(fetched)
    cache.update(fetched)
    save_token_cache(cache_path, cache)
    stats = {"from_cache": len(addresses) - len(missing), "read": len(missing)}
    return tokens, failed, stats
