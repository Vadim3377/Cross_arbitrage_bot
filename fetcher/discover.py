"""Entry point: python -m fetcher.discover

Finds Uniswap V2, SushiSwap and Uniswap V3 pools between whitelisted tokens
and writes data/snapshot_<block>.json for the C++ solver.

We look up whitelist x whitelist pools through each factory instead of
enumerating every pool ever created: it needs a few thousand calls instead
of hundreds of thousands, and the tokens we care about are the liquid ones.
"""

import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import abi
from fetcher.config import (
    BLOCK_OFFSET_FROM_LATEST,
    CHAIN_ID,
    DEX_NAMES,
    MAX_BATCH_RETRIES,
    MIN_LIQUIDITY_WETH,
    MODEL_V3_VIRTUAL,
    MULTICALL_BATCH_SIZE,
    THRESHOLD_TABLE_WETH,
    TOKEN_WHITELIST,
    V3_DEX_NAME,
    V3_FEE_TIERS,
    PIPS_PER_BPS,
    WETH_SYMBOL,
)
from fetcher.liquidity import WEI_PER_WETH, assign_values, format_weth, pools_at_least
from fetcher.models import Pool, Token
from fetcher.multicall import Call, MulticallClient
from fetcher.v2 import fetch_v2_pools, find_v2_pairs, verify_v2_factories
from fetcher.v3 import fetch_v3_pools, find_v3_pools, verify_v3_factory

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RPC_TIMEOUT_SECONDS = 60


def connect() -> Web3:
    """Build the client from RPC_URL in .env so no endpoint or key is committed."""
    load_dotenv()
    rpc_url = os.environ.get("RPC_URL")
    if not rpc_url:
        raise RuntimeError("RPC_URL is not set. Copy .env.example to .env and fill it in.")
    return Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": RPC_TIMEOUT_SECONDS}))


def check_chain(w3: Web3) -> None:
    """Refuse to run against the wrong network: addresses are mainnet-only."""
    chain_id = w3.eth.chain_id
    if chain_id != CHAIN_ID:
        raise RuntimeError(f"RPC is on chain {chain_id}, expected {CHAIN_ID}")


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


def tokens_used_by(pools: list[Pool]) -> set[str]:
    used: set[str] = set()
    for pool in pools:
        used.add(pool.token0)
        used.add(pool.token1)
    return used


def count_by_dex(pools: list[Pool]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for dex in DEX_NAMES:
        counts[dex] = 0
    for pool in pools:
        counts[pool.dex] += 1
    return counts


def count_v3_by_fee_bps(pools: list[Pool]) -> dict[str, int]:
    """Kept V3 pools per fee tier, keyed by fee in bps (as a string for JSON)."""
    counts: dict[str, int] = {}
    for fee in V3_FEE_TIERS:
        counts[str(fee // PIPS_PER_BPS)] = 0
    for pool in pools:
        if pool.dex == V3_DEX_NAME:
            counts[str(pool.fee_bps)] += 1
    return counts


def threshold_table(valued_pools: list[Pool]) -> dict[str, dict[str, int]]:
    """Pools per DEX and distinct tokens at several minimum values.

    Shows how sensitive the graph size is to the minimum pool value, so the
    choice can be justified with data rather than picked blind.
    """
    table: dict[str, dict[str, int]] = {}
    for label, wei in THRESHOLD_TABLE_WETH:
        kept = pools_at_least(valued_pools, wei)
        row = count_by_dex(kept)
        row["total"] = len(kept)
        row["tokens"] = len(tokens_used_by(kept))
        table[label] = row
    return table


def print_threshold_table(table: dict[str, dict[str, int]]) -> None:
    columns = DEX_NAMES + ["total", "tokens"]
    print("min WETH | " + " | ".join(columns))
    for label, row in table.items():
        cells = []
        for column in columns:
            cells.append(str(row[column]))
        print(f"{label:>8} | " + " | ".join(cells))


def pool_to_json(pool: Pool) -> dict:
    """Snapshot form of a pool.

    Big integers are written as decimal strings: JSON numbers are often
    parsed as doubles, which would silently lose precision on uint112/uint160.
    """
    entry = {
        "address": pool.address,
        "dex": pool.dex,
        "model": pool.model,
        "token0": pool.token0,
        "token1": pool.token1,
        "reserve0": str(pool.reserve0),
        "reserve1": str(pool.reserve1),
        "fee_bps": pool.fee_bps,
        "value_weth": format_weth(pool.value_weth_wei),
    }
    if pool.model == MODEL_V3_VIRTUAL:
        entry["sqrt_price_x96"] = str(pool.sqrt_price_x96)
        entry["liquidity"] = str(pool.liquidity)
        entry["tick"] = pool.tick
    return entry


def write_snapshot(block: int, tokens: list[Token], pools: list[Pool]) -> Path:
    """Write the snapshot the C++ solver reads, in a stable order for diffs."""
    sorted_pools = sorted(pools, key=lambda pool: (pool.dex, pool.fee_bps, pool.address))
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
        snapshot["pools"].append(pool_to_json(pool))
    path = DATA_DIR / f"snapshot_{block}.json"
    write_json(path, snapshot)
    return path


def write_json(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(content, file, indent=2)
        file.write("\n")


def split_tokens_by_use(
    tokens: list[Token], pools: list[Pool], reason: str
) -> tuple[list[Token], list[dict]]:
    """Tokens that appear in `pools`, and the rest tagged with `reason`."""
    used = tokens_used_by(pools)
    kept: list[Token] = []
    dropped: list[dict] = []
    for token in tokens:
        if token.address in used:
            kept.append(token)
        else:
            dropped.append({"symbol": token.symbol, "address": token.address, "reason": reason})
    return kept, dropped


def parse_weth(text: str) -> int:
    """A WETH amount typed by a person ("1", "0.5") as integer wei.

    Decimal, not float, so "0.1" means exactly 10**17 wei.
    """
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    if amount < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return int(amount * WEI_PER_WETH)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover pools and write a snapshot.")
    parser.add_argument(
        "--min-weth",
        type=parse_weth,
        default=parse_weth(str(MIN_LIQUIDITY_WETH)),
        help=f"minimum pool value used in the printed summary (default {MIN_LIQUIDITY_WETH}). "
             "The snapshot itself keeps every valued pool.",
    )
    return parser.parse_args(argv)


def elapsed(start: float) -> float:
    return round(time.perf_counter() - start, 3)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    min_weth_wei = args.min_weth
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_start = time.perf_counter()
    stage_seconds: dict[str, float] = {}

    stage_start = time.perf_counter()
    w3 = connect()
    check_chain(w3)
    block = pin_block(w3)
    # check_chain and pin_block are one RPC request each and nothing else.
    setup_requests = 2
    setup_rpc_seconds = time.perf_counter() - stage_start
    client = MulticallClient(w3, block, MULTICALL_BATCH_SIZE, MAX_BATCH_RETRIES)
    stage_seconds["pin_block"] = elapsed(stage_start)
    logger.info("pinned block %d", block)

    stage_start = time.perf_counter()
    tokens = verify_tokens(client)
    stage_seconds["verify_tokens"] = elapsed(stage_start)
    logger.info("verified %d tokens", len(tokens))

    stage_start = time.perf_counter()
    v2_factory_lengths = verify_v2_factories(client)
    verify_v3_factory(client)
    stage_seconds["verify_factories"] = elapsed(stage_start)
    logger.info("factories ok: %s and %s", v2_factory_lengths, V3_DEX_NAME)

    stage_start = time.perf_counter()
    v2_pairs, get_pair_calls = find_v2_pairs(client, tokens)
    stage_seconds["v2_get_pairs"] = elapsed(stage_start)
    logger.info("%d getPair calls, %d V2 pairs exist", get_pair_calls, len(v2_pairs))

    stage_start = time.perf_counter()
    v3_refs, get_pool_calls = find_v3_pools(client, tokens)
    stage_seconds["v3_get_pools"] = elapsed(stage_start)
    logger.info("%d getPool calls, %d V3 pools exist", get_pool_calls, len(v3_refs))

    stage_start = time.perf_counter()
    v2_pools = fetch_v2_pools(client, v2_pairs)
    stage_seconds["v2_fetch_reserves"] = elapsed(stage_start)

    stage_start = time.perf_counter()
    v3_pools, v3_zero_liquidity = fetch_v3_pools(client, v3_refs)
    stage_seconds["v3_fetch_state"] = elapsed(stage_start)

    stage_start = time.perf_counter()
    all_pools = v2_pools + v3_pools
    weth = TOKEN_WHITELIST[WETH_SYMBOL]
    valued, dropped_pools = assign_values(all_pools, weth)
    table = threshold_table(valued)
    at_min = pools_at_least(valued, min_weth_wei)
    stage_seconds["value_pools"] = elapsed(stage_start)
    for reason, count in dropped_pools.items():
        logger.info("left %d pools out of the snapshot: %s", count, reason)

    stage_start = time.perf_counter()
    snapshot_tokens, tokens_without_pools = split_tokens_by_use(
        tokens, valued, "no pool that could be valued"
    )
    min_weth_label = format_weth(min_weth_wei)
    _tokens_at_min, tokens_below_min = split_tokens_by_use(
        tokens, at_min, f"no pool worth >= {min_weth_label} WETH"
    )
    for entry in tokens_below_min:
        logger.info("token %s: %s", entry["symbol"], entry["reason"])
    snapshot_path = write_snapshot(block, snapshot_tokens, valued)
    stage_seconds["write_snapshot"] = elapsed(stage_start)

    total_seconds = time.perf_counter() - run_start
    rpc_wait_seconds = setup_rpc_seconds + client.rpc_seconds
    meta = {
        "block": block,
        "tokens_checked": len(TOKEN_WHITELIST),
        "tokens_verified": len(tokens),
        "tokens_in_snapshot": len(snapshot_tokens),
        "tokens_without_pools": tokens_without_pools,
        "v2_factory_all_pairs_length": v2_factory_lengths,
        "v2_get_pair_calls": get_pair_calls,
        "v2_pairs_existing": len(v2_pairs),
        "v3_get_pool_calls": get_pool_calls,
        "v3_pools_existing": len(v3_refs),
        "v3_pools_zero_liquidity": v3_zero_liquidity,
        "pools_dropped_by_reason": dropped_pools,
        "pools_in_snapshot": len(valued),
        "pools_in_snapshot_by_dex": count_by_dex(valued),
        "min_weth": min_weth_label,
        "pools_at_min_weth": len(at_min),
        "pools_at_min_weth_by_dex": count_by_dex(at_min),
        "v3_pools_at_min_weth_by_fee_bps": count_v3_by_fee_bps(at_min),
        "tokens_at_min_weth": len(tokens_used_by(at_min)),
        "tokens_below_min_weth": tokens_below_min,
        "threshold_table": table,
        "multicall_batch_size": MULTICALL_BATCH_SIZE,
        "rpc_requests": setup_requests + client.rpc_requests,
        "rpc_wait_seconds": round(rpc_wait_seconds, 3),
        "rpc_wait_fraction": round(rpc_wait_seconds / total_seconds, 3),
        "stage_seconds": stage_seconds,
        "total_seconds": round(total_seconds, 3),
    }
    write_json(DATA_DIR / f"snapshot_{block}.meta.json", meta)
    logger.info("wrote %s", snapshot_path)
    print(json.dumps(meta, indent=2))
    print_threshold_table(table)


if __name__ == "__main__":
    main()
