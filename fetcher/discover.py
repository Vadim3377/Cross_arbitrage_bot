"""Entry point: python -m fetcher.discover

Finds Uniswap V2 / SushiSwap pools between whitelisted tokens and writes
data/snapshot_<block>.json for the C++ solver.

We look up whitelist x whitelist pairs through each factory instead of
enumerating all ~400k V2 pairs: it needs a few thousand calls instead of
hundreds of thousands, and the tokens we care about are the liquid ones anyway.
"""

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import abi
from fetcher.config import (
    BLOCK_OFFSET_FROM_LATEST,
    CHAIN_ID,
    FACTORIES,
    MAX_BATCH_RETRIES,
    MIN_LIQUIDITY_WETH,
    MULTICALL_BATCH_SIZE,
    TOKEN_WHITELIST,
    V2_FEE_BPS,
    WETH_SYMBOL,
)
from fetcher.liquidity import filter_by_liquidity
from fetcher.models import PairRef, Pool, Token
from fetcher.multicall import Call, MulticallClient

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
RPC_TIMEOUT_SECONDS = 60
WEI_PER_ETHER = 10**18


def connect() -> Web3:
    """Connect using RPC_URL from .env so no endpoint or key is committed."""
    load_dotenv()
    rpc_url = os.environ.get("RPC_URL")
    if not rpc_url:
        raise RuntimeError("RPC_URL is not set. Copy .env.example to .env and fill it in.")
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": RPC_TIMEOUT_SECONDS}))
    chain_id = w3.eth.chain_id
    if chain_id != CHAIN_ID:
        raise RuntimeError(f"RPC is on chain {chain_id}, expected {CHAIN_ID}")
    return w3


def pin_block(w3: Web3) -> int:
    """A block a little behind head, so a reorg is unlikely to invalidate it."""
    return w3.eth.block_number - BLOCK_OFFSET_FROM_LATEST


def verify_tokens(client: MulticallClient) -> list[Token]:
    """Check every whitelisted address on-chain; raise if any is wrong.

    The addresses are typed by hand, so a typo would silently put the wrong
    token in the graph. We collect every problem before raising so a single
    run shows all of them.
    """
    symbols = list(TOKEN_WHITELIST.keys())
    calls: list[Call] = []
    for symbol in symbols:
        address = TOKEN_WHITELIST[symbol]
        calls.append(Call(address, abi.encode_call(abi.ERC20_SYMBOL, [], [])))
        calls.append(Call(address, abi.encode_call(abi.ERC20_DECIMALS, [], [])))
    results = client.run(calls)

    problems: list[str] = []
    tokens: list[Token] = []
    for index, expected_symbol in enumerate(symbols):
        address = TOKEN_WHITELIST[expected_symbol]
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
            problems.append(
                f"{expected_symbol}: on-chain symbol at {address} is {actual_symbol!r}"
            )
            continue
        if len(symbol_result.data) == abi.BYTES32_RETURN_LENGTH:
            logger.info("%s returns symbol() as bytes32; decoded explicitly", expected_symbol)

        decimals = abi.decode_uint(decimals_result.data)
        tokens.append(Token(address=address, symbol=actual_symbol, decimals=decimals))

    if problems:
        raise RuntimeError("token verification failed:\n  " + "\n  ".join(problems))
    return tokens


def verify_factories(client: MulticallClient) -> dict[str, int]:
    """Confirm each factory address is a live V2 factory (allPairsLength > 0)."""
    names = list(FACTORIES.keys())
    calls: list[Call] = []
    for name in names:
        calls.append(Call(FACTORIES[name], abi.encode_call(abi.FACTORY_ALL_PAIRS_LENGTH, [], [])))
    results = client.run(calls)

    lengths: dict[str, int] = {}
    for name, result in zip(names, results):
        if not result.success or len(result.data) == 0:
            raise RuntimeError(f"{name}: allPairsLength() failed at {FACTORIES[name]}")
        length = abi.decode_uint(result.data)
        if length == 0:
            raise RuntimeError(f"{name}: allPairsLength() is 0 at {FACTORIES[name]}")
        lengths[name] = length
    return lengths


def find_pairs(client: MulticallClient, tokens: list[Token]) -> tuple[list[PairRef], int]:
    """getPair for every unordered token pair on every factory.

    Returns the existing pairs and the number of getPair calls made.
    """
    candidates: list[tuple[str, str, str]] = []
    for i in range(len(tokens)):
        for j in range(i + 1, len(tokens)):
            for dex in FACTORIES:
                candidates.append((dex, tokens[i].address, tokens[j].address))

    calls: list[Call] = []
    for dex, token_a, token_b in candidates:
        data = abi.encode_call(abi.FACTORY_GET_PAIR, ["address", "address"], [token_a, token_b])
        calls.append(Call(FACTORIES[dex], data))
    results = client.run(calls)

    pairs: list[PairRef] = []
    for (dex, token_a, token_b), result in zip(candidates, results):
        if not result.success:
            raise RuntimeError(f"{dex}: getPair({token_a}, {token_b}) failed")
        pair_address = abi.decode_address(result.data)
        if pair_address == ZERO_ADDRESS:
            continue
        pairs.append(PairRef(address=pair_address, dex=dex, token_a=token_a, token_b=token_b))
    return pairs, len(calls)


def fetch_pools(client: MulticallClient, pairs: list[PairRef]) -> list[Pool]:
    """Read token0 and reserves for every existing pair.

    token0 tells us which reserve belongs to which token. V2 always sorts
    tokens by address, so we also check that as a sanity test of the data.
    """
    calls: list[Call] = []
    for pair in pairs:
        calls.append(Call(pair.address, abi.encode_call(abi.PAIR_TOKEN0, [], [])))
        calls.append(Call(pair.address, abi.encode_call(abi.PAIR_GET_RESERVES, [], [])))
    results = client.run(calls)

    pools: list[Pool] = []
    for index, pair in enumerate(pairs):
        token0_result = results[2 * index]
        reserves_result = results[2 * index + 1]
        if not token0_result.success or not reserves_result.success:
            raise RuntimeError(f"{pair.dex}: reading pair {pair.address} failed")

        token0 = abi.decode_address(token0_result.data)
        token1 = pair.token_b
        if token0 == pair.token_b:
            token1 = pair.token_a
        elif token0 != pair.token_a:
            raise RuntimeError(f"{pair.address}: token0 {token0} is not one of its tokens")
        if int(token0, 16) > int(token1, 16):
            raise RuntimeError(f"{pair.address}: token0 is not the lower address")

        reserve0, reserve1 = abi.decode_reserves(reserves_result.data)
        pools.append(Pool(
            address=pair.address,
            dex=pair.dex,
            token0=token0,
            token1=token1,
            reserve0=reserve0,
            reserve1=reserve1,
            fee_bps=V2_FEE_BPS,
        ))
    return pools


def tokens_used_by(pools: list[Pool]) -> set[str]:
    used: set[str] = set()
    for pool in pools:
        used.add(pool.token0)
        used.add(pool.token1)
    return used


def count_by_dex(pools: list[Pool]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for dex in FACTORIES:
        counts[dex] = 0
    for pool in pools:
        counts[pool.dex] += 1
    return counts


def write_snapshot(block: int, tokens: list[Token], pools: list[Pool]) -> Path:
    """Write the snapshot the C++ solver reads.

    Reserves are written as decimal strings: JSON numbers are often parsed as
    doubles, which would silently lose precision on uint112 values.
    """
    sorted_pools = sorted(pools, key=lambda pool: (pool.dex, pool.address))
    snapshot = {
        "chain_id": CHAIN_ID,
        "block": block,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tokens": [],
        "pools": [],
    }
    for token in tokens:
        snapshot["tokens"].append({
            "address": token.address,
            "symbol": token.symbol,
            "decimals": token.decimals,
        })
    for pool in sorted_pools:
        snapshot["pools"].append({
            "address": pool.address,
            "dex": pool.dex,
            "token0": pool.token0,
            "token1": pool.token1,
            "reserve0": str(pool.reserve0),
            "reserve1": str(pool.reserve1),
            "fee_bps": pool.fee_bps,
        })
    path = DATA_DIR / f"snapshot_{block}.json"
    write_json(path, snapshot)
    return path


def write_json(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(content, file, indent=2)
        file.write("\n")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_start = time.perf_counter()
    stage_seconds: dict[str, float] = {}

    stage_start = time.perf_counter()
    w3 = connect()
    block = pin_block(w3)
    # connect() makes 1 request (chain id) and pin_block() makes 1 (block number).
    setup_requests = 2
    client = MulticallClient(w3, block, MULTICALL_BATCH_SIZE, MAX_BATCH_RETRIES)
    stage_seconds["pin_block"] = round(time.perf_counter() - stage_start, 3)
    logger.info("pinned block %d", block)

    stage_start = time.perf_counter()
    tokens = verify_tokens(client)
    stage_seconds["verify_tokens"] = round(time.perf_counter() - stage_start, 3)
    logger.info("verified %d tokens", len(tokens))

    stage_start = time.perf_counter()
    factory_pair_counts = verify_factories(client)
    stage_seconds["verify_factories"] = round(time.perf_counter() - stage_start, 3)
    logger.info("factories ok: %s", factory_pair_counts)

    stage_start = time.perf_counter()
    pairs, get_pair_calls = find_pairs(client, tokens)
    stage_seconds["get_pairs"] = round(time.perf_counter() - stage_start, 3)
    logger.info("%d getPair calls, %d pairs exist", get_pair_calls, len(pairs))

    stage_start = time.perf_counter()
    pools = fetch_pools(client, pairs)
    stage_seconds["fetch_reserves"] = round(time.perf_counter() - stage_start, 3)

    stage_start = time.perf_counter()
    weth = TOKEN_WHITELIST[WETH_SYMBOL]
    kept, dropped_pools = filter_by_liquidity(pools, weth, MIN_LIQUIDITY_WETH * WEI_PER_ETHER)
    stage_seconds["liquidity_filter"] = round(time.perf_counter() - stage_start, 3)
    for reason, count in dropped_pools.items():
        logger.info("dropped %d pools: %s", count, reason)

    stage_start = time.perf_counter()
    used = tokens_used_by(kept)
    snapshot_tokens: list[Token] = []
    dropped_tokens: list[dict[str, str]] = []
    for token in tokens:
        if token.address in used:
            snapshot_tokens.append(token)
        else:
            dropped_tokens.append({
                "symbol": token.symbol,
                "address": token.address,
                "reason": f"no pool with >= {MIN_LIQUIDITY_WETH} WETH of liquidity",
            })
    for entry in dropped_tokens:
        logger.info("dropped token %s: %s", entry["symbol"], entry["reason"])
    snapshot_path = write_snapshot(block, snapshot_tokens, kept)
    stage_seconds["write_snapshot"] = round(time.perf_counter() - stage_start, 3)

    meta = {
        "block": block,
        "tokens_checked": len(TOKEN_WHITELIST),
        "tokens_verified": len(tokens),
        "tokens_in_snapshot": len(snapshot_tokens),
        "dropped_tokens": dropped_tokens,
        "factory_all_pairs_length": factory_pair_counts,
        "get_pair_calls": get_pair_calls,
        "pairs_existing": len(pairs),
        "pools_after_filter": len(kept),
        "pools_after_filter_by_dex": count_by_dex(kept),
        "pools_dropped_by_reason": dropped_pools,
        "min_liquidity_weth": MIN_LIQUIDITY_WETH,
        "multicall_batch_size": MULTICALL_BATCH_SIZE,
        "rpc_requests": setup_requests + client.rpc_requests,
        "stage_seconds": stage_seconds,
        "total_seconds": round(time.perf_counter() - run_start, 3),
    }
    write_json(DATA_DIR / f"snapshot_{block}.meta.json", meta)
    logger.info("wrote %s", snapshot_path)
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
