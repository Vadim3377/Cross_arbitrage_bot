"""Entry point: python -m fetcher.discover [--mode full|whitelist] [--refresh [--full-state]] [--min-weth 1] [--out F]

Builds data/snapshot_<block>.json for the C++ solver: Uniswap V2, SushiSwap
and Uniswap V3 pools, their state, value and depth, all at one pinned block.

Modes:
  full (default)  every pool any factory ever created, found from its
                  creation events (PairCreated / PoolCreated logs).
  whitelist       only pools between ~40 hand-picked tokens, found by asking
                  each factory getPair / getPool for every token pair.

Incremental runs: creation logs are cached in data/cache/ (not committed),
together with an index of the pools they announce (fetcher/pool_index.py),
so a later run only fetches and decodes logs for blocks after the cache.

--refresh is the quick update. It requires the cache (so it can never turn
into a multi-hour scan by accident), skips the deployment-block checks
(done when the cache was built), and re-reads state only for *tracked*
pools: those in the latest snapshot in data/ (worth >= 0.1 WETH) plus every
pool created since that snapshot's block. The other ~570,000 known pools
were empty or nearly so at the last full read and are skipped.

--refresh --full-state re-reads every known pool instead, like a plain full
run, and re-reads all token metadata instead of using data/cache/tokens.json. Use it now and then (and before a snapshot you will publish): a pool
that was dead at the last full read can be refilled later, and only a full
state read notices.

Ordering detail: public RPCs only serve state for recent blocks, while the
log scan can take a long time. So logs are fetched up to the chain head
first (and cached), then the block is pinned, the logs are caught up to
exactly that block, and every state read happens at it.
"""

import argparse
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import abi
from fetcher.config import (
    BLOCK_OFFSET_FROM_LATEST,
    CHAIN_ID,
    DEPTH_THRESHOLDS_WETH,
    DEX_NAMES,
    LOGS_GROW_AFTER_SUCCESSES,
    LOGS_INITIAL_BLOCK_RANGE,
    LOGS_MAX_BLOCK_RANGE,
    MAX_BATCH_RETRIES,
    MIN_LIQUIDITY_WETH,
    MODEL_V3_VIRTUAL,
    MULTICALL_BATCH_SIZE,
    PIPS_PER_BPS,
    PRICE_REFERENCE_MIN_WEI,
    SNAPSHOT_MIN_VALUE_WEI,
    TICK_DATA_MIN_VALUE_WEI,
    TICK_WORDS_EACH_SIDE,
    TOKEN_WHITELIST,
    V2_FACTORIES,
    V2_FACTORY_DEPLOY_BLOCKS,
    V3_DEX_NAME,
    V3_FACTORY,
    V3_FACTORY_DEPLOY_BLOCK,
    V3_FEE_TIERS,
    VALUE_THRESHOLDS_WETH,
    WEI_PER_WETH,
    WETH_SYMBOL,
)
from fetcher.depth import compute_depth
from fetcher.liquidity import format_weth, pools_at_least, token_prices, value_pools
from fetcher.logs import LogFetcher, cached_last_block, verify_deploy_block
from fetcher.models import PairRef, Pool, Token
from fetcher.pool_index import CreatedPool, decode_v2_log, decode_v3_log, update_pool_index
from fetcher.multicall import MulticallClient
from fetcher.redact import install_log_redaction, mask_url, redact, register_url
from fetcher.staleness import fetch_v3_last_update
from fetcher.tokens import cached_metadata, fetch_metadata, verify_whitelist
from fetcher.v2 import fetch_v2_pools, find_v2_pairs, v2_refs_from_index, verify_v2_factories
from fetcher.v3 import fetch_tick_data, fetch_v3_pools, find_v3_pools, v3_refs_from_index, verify_v3_factory

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
TOKEN_CACHE_PATH = CACHE_DIR / "tokens.json"
RPC_TIMEOUT_SECONDS = 60
# A getLogs reply normally takes a second or two even for wide ranges, but
# some endpoints stall one request for about a minute. A shorter timeout
# (then a smaller range) is much faster than waiting each stall out.
LOGS_TIMEOUT_SECONDS = 20
LOGS_MAX_RETRIES = 6
LOGS_HEAD_WAIT_SECONDS = 5
LOGS_HEAD_WAIT_ATTEMPTS = 24


class RpcCounter:
    """Requests and waiting time for the few direct (non-batched) RPC calls."""

    def __init__(self) -> None:
        self.requests = 0
        self.seconds = 0.0

    def call(self, function):
        self.requests += 1
        start = time.perf_counter()
        try:
            return function()
        finally:
            self.seconds += time.perf_counter() - start


class StageTimer:
    """Wall-clock seconds per named stage, for the meta file."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}
        self.current = ""
        self.started = 0.0

    def start(self, name: str) -> None:
        self.current = name
        self.started = time.perf_counter()
        logger.info("stage: %s", name)

    def stop(self) -> None:
        self.seconds[self.current] = round(time.perf_counter() - self.started, 3)


# --- Connections --------------------------------------------------------------

def connect(url: str, timeout_seconds: int) -> Web3:
    return Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": timeout_seconds}))


def rpc_urls() -> tuple[str, str]:
    """RPC_URL serves state; LOGS_RPC_URL (optional) serves historical logs
    and deployment checks, which many free endpoints refuse. Both from .env
    so no endpoint or key is committed."""
    load_dotenv(ROOT_DIR / ".env")
    rpc_url = os.environ.get("RPC_URL")
    if not rpc_url:
        raise RuntimeError("RPC_URL is not set. Copy .env.example to .env and fill it in.")
    logs_url = os.environ.get("LOGS_RPC_URL")
    if not logs_url:
        logs_url = rpc_url
    register_url(rpc_url)
    register_url(logs_url)
    return rpc_url, logs_url


def check_chain(w3: Web3, counter: RpcCounter) -> None:
    """Refuse to run against the wrong network: addresses are mainnet-only."""
    chain_id = counter.call(lambda: w3.eth.chain_id)
    if chain_id != CHAIN_ID:
        raise RuntimeError(f"RPC is on chain {chain_id}, expected {CHAIN_ID}")


def wait_for_logs_head(logs_w3: Web3, block: int, counter: RpcCounter) -> None:
    """The logs RPC may lag the state RPC by a block or two; wait for it."""
    for _ in range(LOGS_HEAD_WAIT_ATTEMPTS):
        head = counter.call(lambda: logs_w3.eth.block_number)
        if head >= block:
            return
        time.sleep(LOGS_HEAD_WAIT_SECONDS)
    raise RuntimeError(f"logs RPC never reached pinned block {block}")


# --- Discovery ----------------------------------------------------------------

def log_sources() -> list[tuple[str, str, str, int]]:
    """(cache name, factory, event topic, deployment block) per factory."""
    sources = []
    for dex, factory in V2_FACTORIES.items():
        sources.append((dex, factory, abi.event_topic(abi.V2_PAIR_CREATED_EVENT), V2_FACTORY_DEPLOY_BLOCKS[dex]))
    sources.append((V3_DEX_NAME, V3_FACTORY, abi.event_topic(abi.V3_POOL_CREATED_EVENT), V3_FACTORY_DEPLOY_BLOCK))
    return sources


def check_caches_exist() -> None:
    """--refresh promises a short run; without a cache it would be a full scan."""
    for name, factory, topic, deploy_block in log_sources():
        if cached_last_block(CACHE_DIR, name, factory, topic, deploy_block) is None:
            raise RuntimeError(f"--refresh needs a log cache for {name} in {CACHE_DIR}; run without --refresh first")


def created_up_to(created: list[CreatedPool], block: int) -> list[CreatedPool]:
    """The cache can run past the pinned block (logs are prefetched to the
    chain head); only pools that existed at the pinned block count."""
    kept: list[CreatedPool] = []
    for pool in created:
        if pool.block <= block:
            kept.append(pool)
    return kept


def discover_from_logs(
    fetcher: LogFetcher, block: int, v2_lengths: dict[str, int]
) -> tuple[list[PairRef], list[PairRef], dict[str, int], dict]:
    """Every pool created up to the pinned block, with the V2 integrity check.

    Returns V2/Sushi refs, V3 refs, each pool's creation block (by address)
    and the meta report. v2_refs_from_index raises if #logs !=
    allPairsLength(), so reaching the report line means the check passed.
    The V3 factory keeps no pool counter, so there is nothing to check V3
    against.
    """
    v2_refs: list[PairRef] = []
    v3_refs: list[PairRef] = []
    created_block: dict[str, int] = {}
    report: dict = {}
    for name, factory, topic, deploy_block in log_sources():
        cache = fetcher.update(name, factory, topic, deploy_block, block)
        decoder = decode_v2_log
        if name == V3_DEX_NAME:
            decoder = decode_v3_log
        all_created, decoded_now = update_pool_index(CACHE_DIR, name, cache.identity, decoder)
        created = created_up_to(all_created, block)
        for pool in created:
            created_block[pool.address] = pool.block
        if name == V3_DEX_NAME:
            v3_refs = v3_refs_from_index(created)
            report[name] = {"logs_found": len(created), "integrity_check": "not available (no pool counter)"}
        else:
            v2_refs.extend(v2_refs_from_index(name, created, v2_lengths[name]))
            report[name] = {
                "logs_found": len(created),
                "all_pairs_length": v2_lengths[name],
                "integrity_check": "passed",
            }
        report[name]["logs_decoded_this_run"] = decoded_now
        logger.info("%s: %d creation logs (%d decoded this run)", name, len(created), decoded_now)
    return v2_refs, v3_refs, created_block, report


# --- Tracked pools (--refresh) ------------------------------------------------

def latest_snapshot_path() -> Path | None:
    """The snapshot with the highest block in data/ (normally the committed one)."""
    best: Path | None = None
    best_block = -1
    for path in DATA_DIR.glob("snapshot_*.json"):
        if path.name.endswith(".meta.json"):
            continue
        block = int(path.stem.split("_")[1])
        if block > best_block:
            best = path
            best_block = block
    return best


def snapshot_pool_addresses(path: Path) -> tuple[int, set[str]]:
    """(block, addresses of its pools). Snapshots only hold pools worth >= 0.1 WETH."""
    with open(path, encoding="utf-8") as file:
        snapshot = json.load(file)
    addresses: set[str] = set()
    for pool in snapshot["pools"]:
        addresses.add(pool["address"])
    return snapshot["block"], addresses


def select_tracked(
    refs: list[PairRef], created_block: dict[str, int], base_block: int, base_addresses: set[str]
) -> tuple[list[PairRef], int]:
    """Pools in the base snapshot, plus pools created after its block.
    Returns the tracked refs and how many of them are new."""
    tracked: list[PairRef] = []
    new_pools = 0
    for ref in refs:
        if created_block[ref.address] > base_block:
            tracked.append(ref)
            new_pools += 1
        elif ref.address in base_addresses:
            tracked.append(ref)
    return tracked, new_pools


def tracked_refs(
    v2_refs: list[PairRef], v3_refs: list[PairRef], created_block: dict[str, int]
) -> tuple[list[PairRef], list[PairRef], dict]:
    """Narrow both ref lists to tracked pools; the dict goes to the meta file."""
    base_path = latest_snapshot_path()
    if base_path is None:
        raise RuntimeError("--refresh needs a snapshot in data/ to know which pools to track; add --full-state")
    base_block, base_addresses = snapshot_pool_addresses(base_path)
    v2_tracked, v2_new = select_tracked(v2_refs, created_block, base_block, base_addresses)
    v3_tracked, v3_new = select_tracked(v3_refs, created_block, base_block, base_addresses)
    scope = {
        "pools": "tracked",
        "base_snapshot_block": base_block,
        "base_snapshot_pools": len(base_addresses),
        "known_pools": len(v2_refs) + len(v3_refs),
        "tracked_pools": len(v2_tracked) + len(v3_tracked),
        "new_pools_since_snapshot": v2_new + v3_new,
    }
    logger.info(
        "tracking %d of %d known pools (%d new since block %d)",
        scope["tracked_pools"], scope["known_pools"], scope["new_pools_since_snapshot"], base_block,
    )
    return v2_tracked, v3_tracked, scope


def log_fetch_report(fetcher: LogFetcher) -> dict:
    """Per source: getLogs calls, retries, range shrinks, logs fetched this
    run (not from cache) and seconds spent waiting on getLogs."""
    report: dict = {}
    for name, stats in fetcher.sources.items():
        entry = dict(stats)
        entry["seconds"] = round(stats["seconds"], 3)
        report[name] = entry
    return report


# --- Tables for the meta file -------------------------------------------------

def count_by_dex(pools: list[Pool]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for dex in DEX_NAMES:
        counts[dex] = 0
    for pool in pools:
        counts[pool.dex] += 1
    return counts


def tokens_used_by(pools: list[Pool]) -> set[str]:
    used: set[str] = set()
    for pool in pools:
        used.add(pool.token0)
        used.add(pool.token1)
    return used


def value_table(pools: list[Pool]) -> dict[str, dict[str, int]]:
    """Pools per DEX and distinct tokens at each value threshold."""
    table: dict[str, dict[str, int]] = {}
    for label, wei in VALUE_THRESHOLDS_WETH:
        kept = pools_at_least(pools, wei)
        row = count_by_dex(kept)
        row["total"] = len(kept)
        row["tokens"] = len(tokens_used_by(kept))
        table[label] = row
    return table


def depth_table(pools: list[Pool]) -> dict[str, dict[str, int]]:
    """At each depth threshold: pools (per DEX) with at least one direction
    that deep, the number of such directed edges, and distinct tokens."""
    table: dict[str, dict[str, int]] = {}
    for label, wei in DEPTH_THRESHOLDS_WETH:
        kept: list[Pool] = []
        edges = 0
        for pool in pools:
            deep_directions = 0
            for depth in pool.depth_wei:
                if depth >= wei:
                    deep_directions += 1
            if deep_directions > 0:
                kept.append(pool)
                edges += deep_directions
        row = count_by_dex(kept)
        row["total"] = len(kept)
        row["edges"] = edges
        row["tokens"] = len(tokens_used_by(kept))
        table[label] = row
    return table


def count_v3_by_fee_bps(pools: list[Pool]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for fee in V3_FEE_TIERS:
        counts[str(fee // PIPS_PER_BPS)] = 0
    for pool in pools:
        if pool.dex == V3_DEX_NAME:
            counts[str(pool.fee_bps)] += 1
    return counts


def count_reasons(reasons: dict[str, str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for reason in reasons.values():
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def depth_flag_counts(pools: list[Pool]) -> dict[str, int]:
    counts = {"pools_truncated": 0, "directions_truncated": 0, "pools_in_range_only": 0}
    for pool in pools:
        if pool.depth_in_range_only:
            counts["pools_in_range_only"] += 1
        if pool.depth_truncated is not None:
            truncated_here = 0
            for flag in pool.depth_truncated:
                if flag:
                    truncated_here += 1
            if truncated_here > 0:
                counts["pools_truncated"] += 1
            counts["directions_truncated"] += truncated_here
    return counts


# --- Snapshot output ----------------------------------------------------------

def pool_to_json(pool: Pool) -> dict:
    """Snapshot form of a pool.

    Big integers are written as decimal strings: JSON numbers are often
    parsed as doubles, which would silently lose precision.
    depth_1pct_weth is [token0 -> token1, token1 -> token0].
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
        "depth_1pct_weth": [format_weth(pool.depth_wei[0]), format_weth(pool.depth_wei[1])],
    }
    if pool.last_update_ts is not None:
        entry["last_update_ts"] = pool.last_update_ts
    if pool.model == MODEL_V3_VIRTUAL:
        entry["sqrt_price_x96"] = str(pool.sqrt_price_x96)
        entry["liquidity"] = str(pool.liquidity)
        entry["tick"] = pool.tick
        entry["tick_spacing"] = pool.tick_spacing
        if pool.ticks is None:
            entry["depth_in_range_only"] = True
        else:
            ticks = []
            for tick, net in pool.ticks:
                ticks.append([str(tick), str(net)])
            entry["ticks"] = ticks
            entry["tick_range_covered"] = [pool.tick_range[0], pool.tick_range[1]]
            entry["depth_truncated"] = pool.depth_truncated
    return entry


def write_json(path: Path, content, indent: int | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(content, file, indent=indent)
        file.write("\n")


def default_snapshot_path(block: int) -> Path:
    """Where a snapshot goes when --out is not given."""
    return DATA_DIR / f"snapshot_{block}.json"


def meta_path_for(snapshot_path: Path) -> Path:
    """snapshot_X.json -> snapshot_X.meta.json, in the same folder."""
    return snapshot_path.with_name(snapshot_path.stem + ".meta.json")


def write_snapshot(path: Path, block: int, block_timestamp: int, tokens: list[Token], pools: list[Pool]) -> Path:
    """Write the snapshot the solver reads, in a stable order for diffs.

    One pool per line (no indentation inside pools): readable in a diff,
    and several times smaller than fully indented JSON.
    """
    sorted_pools = sorted(pools, key=lambda pool: (pool.dex, pool.fee_bps, pool.address))
    sorted_tokens = sorted(tokens, key=lambda token: token.address)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "chain_id": CHAIN_ID,
        "block": block,
        "block_timestamp": block_timestamp,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write("{\n")
        for key, value in header.items():
            file.write(f"  {json.dumps(key)}: {json.dumps(value)},\n")
        file.write('  "tokens": [\n')
        write_json_lines(file, [token_to_json(token) for token in sorted_tokens])
        file.write("  ],\n")
        file.write('  "pools": [\n')
        write_json_lines(file, [pool_to_json(pool) for pool in sorted_pools])
        file.write("  ]\n}\n")
    return path


def token_to_json(token: Token) -> dict:
    return {"address": token.address, "symbol": token.symbol, "decimals": token.decimals}


def write_json_lines(file, items: list[dict]) -> None:
    for index, item in enumerate(items):
        separator = ","
        if index == len(items) - 1:
            separator = ""
        file.write("    " + json.dumps(item) + separator + "\n")


# --- Command line -------------------------------------------------------------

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
    parser.add_argument("--mode", choices=["full", "whitelist"], default="full")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="full mode only: reuse the cached creation logs (must exist), fetch only "
             "newer logs, and re-read state only for tracked pools (latest snapshot's "
             "pools + pools created since)",
    )
    parser.add_argument(
        "--full-state",
        action="store_true",
        help="with --refresh: re-read state for every known pool (and all token metadata), to catch dead pools "
             "that came back to life",
    )
    parser.add_argument(
        "--min-weth",
        type=parse_weth,
        default=parse_weth(str(MIN_LIQUIDITY_WETH)),
        help=f"minimum pool value used in the printed summary (default {MIN_LIQUIDITY_WETH}). "
             "The snapshot itself keeps every pool worth >= 0.1 WETH.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="snapshot path (default data/snapshot_<block>.json); the meta file "
             "is written next to it as <name>.meta.json",
    )
    args = parser.parse_args(argv)
    if args.refresh and args.mode != "full":
        parser.error("--refresh only applies to --mode full")
    if args.full_state and not args.refresh:
        parser.error("--full-state only applies with --refresh (a run without --refresh reads every pool)")
    return args


# --- Pipeline -----------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    """Runs the pipeline; any failure is logged with RPC URLs masked
    (a traceback would otherwise print the API key inside an HTTP error)."""
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    install_log_redaction()
    try:
        run(args)
    except Exception:
        logger.error("discovery failed:\n%s", redact(traceback.format_exc()))
        sys.exit(1)


def run(args: argparse.Namespace) -> None:
    run_start = time.perf_counter()
    timer = StageTimer()
    direct = RpcCounter()
    meta: dict = {"mode": args.mode, "refresh": args.refresh, "full_state": args.full_state}

    rpc_url, logs_url = rpc_urls()
    w3 = connect(rpc_url, RPC_TIMEOUT_SECONDS)
    logs_w3 = connect(logs_url, LOGS_TIMEOUT_SECONDS)
    log_fetcher = LogFetcher(
        logs_w3, CACHE_DIR, LOGS_INITIAL_BLOCK_RANGE, LOGS_MAX_BLOCK_RANGE,
        LOGS_GROW_AFTER_SUCCESSES, LOGS_MAX_RETRIES,
    )
    meta["endpoints"] = {"state": mask_url(rpc_url), "logs": mask_url(logs_url)}

    timer.start("connect")
    check_chain(w3, direct)
    if args.mode == "full":
        check_chain(logs_w3, direct)
    timer.stop()

    if args.refresh:
        check_caches_exist()
    if args.mode == "full" and not args.refresh:
        timer.start("verify_deploy_blocks")
        for _name, factory, _topic, deploy_block in log_sources():
            direct.call(lambda f=factory, b=deploy_block: verify_deploy_block(logs_w3, f, b))
            # verify_deploy_block makes two getCode requests; call() counted one.
            direct.requests += 1
        timer.stop()

    if args.mode == "full":
        timer.start("prefetch_logs_to_head")
        head = direct.call(lambda: logs_w3.eth.block_number)
        for name, factory, topic, deploy_block in log_sources():
            log_fetcher.update(name, factory, topic, deploy_block, head)
        timer.stop()

    timer.start("pin_block")
    block = direct.call(lambda: w3.eth.block_number) - BLOCK_OFFSET_FROM_LATEST
    client = MulticallClient(w3, block, MULTICALL_BATCH_SIZE, MAX_BATCH_RETRIES)
    meta["block"] = block
    timer.stop()
    logger.info("pinned block %d", block)

    timer.start("verify_factories")
    v2_lengths = verify_v2_factories(client)
    verify_v3_factory(client)
    timer.stop()

    if args.mode == "full":
        timer.start("logs_to_pinned_block")
        wait_for_logs_head(logs_w3, block, direct)
        v2_refs, v3_refs, created_block, logs_report = discover_from_logs(log_fetcher, block, v2_lengths)
        meta["creation_logs"] = logs_report
        meta["log_fetch"] = log_fetch_report(log_fetcher)
        meta["pools_discovered"] = {"v2_and_sushiswap": len(v2_refs), V3_DEX_NAME: len(v3_refs)}
        timer.stop()
        if args.refresh and not args.full_state:
            timer.start("select_tracked")
            v2_refs, v3_refs, meta["state_scope"] = tracked_refs(v2_refs, v3_refs, created_block)
            timer.stop()
        else:
            meta["state_scope"] = {"pools": "all", "known_pools": len(v2_refs) + len(v3_refs)}
    else:
        timer.start("whitelist_lookup")
        whitelist = verify_whitelist(client)
        v2_refs, get_pair_calls = find_v2_pairs(client, whitelist)
        v3_refs, get_pool_calls = find_v3_pools(client, whitelist)
        meta["whitelist_lookup"] = {"get_pair_calls": get_pair_calls, "get_pool_calls": get_pool_calls}
        meta["pools_discovered"] = {"v2_and_sushiswap": len(v2_refs), V3_DEX_NAME: len(v3_refs)}
        timer.stop()
    # Pools whose state is read this run: all discovered, or only the tracked ones.
    meta["pools_state_read"] = {"v2_and_sushiswap": len(v2_refs), V3_DEX_NAME: len(v3_refs)}

    timer.start("v2_state")
    v2_pools, v2_dropped = fetch_v2_pools(client, v2_refs)
    timer.stop()

    timer.start("v3_state")
    v3_pools, v3_dropped = fetch_v3_pools(client, v3_refs)
    timer.stop()
    meta["state_drops"] = {"v2_and_sushiswap": v2_dropped, V3_DEX_NAME: v3_dropped}

    timer.start("valuation")
    weth = TOKEN_WHITELIST[WETH_SYMBOL]
    live_pools = v2_pools + v3_pools
    prices, unpriced = token_prices(live_pools, weth, PRICE_REFERENCE_MIN_WEI)
    valued, valuation_drops = value_pools(live_pools, prices)
    snapshot_pools = pools_at_least(valued, SNAPSHOT_MIN_VALUE_WEI)
    valuation_drops["value below 0.1 WETH"] = len(valued) - len(snapshot_pools)
    meta["tokens_priced"] = len(prices)
    meta["tokens_unpriced"] = count_reasons(unpriced)
    meta["valuation_drops"] = valuation_drops
    timer.stop()

    timer.start("token_metadata")
    addresses = sorted(tokens_used_by(snapshot_pools))
    if args.mode == "full":
        tokens_by_address, token_failures, meta["token_metadata"] = cached_metadata(
            client, addresses, TOKEN_CACHE_PATH, args.full_state
        )
    else:
        tokens_by_address, token_failures = fetch_metadata(client, addresses)
    kept_pools: list[Pool] = []
    for pool in snapshot_pools:
        if pool.token0 in tokens_by_address and pool.token1 in tokens_by_address:
            kept_pools.append(pool)
    meta["token_metadata_drops"] = {"tokens": count_reasons(token_failures), "pools": len(snapshot_pools) - len(kept_pools)}
    snapshot_pools = kept_pools
    timer.stop()

    timer.start("tick_data")
    tick_candidates: list[Pool] = []
    for pool in snapshot_pools:
        if pool.model == MODEL_V3_VIRTUAL and pool.value_weth_wei >= TICK_DATA_MIN_VALUE_WEI:
            tick_candidates.append(pool)
    meta["tick_data"] = fetch_tick_data(client, tick_candidates, TICK_WORDS_EACH_SIDE)
    meta["tick_data"]["words_each_side"] = TICK_WORDS_EACH_SIDE
    timer.stop()

    timer.start("last_update")
    block_timestamp = direct.call(lambda: w3.eth.get_block(block)["timestamp"])
    meta["last_update"] = fetch_v3_last_update(client, snapshot_pools)
    meta["last_update"]["block_timestamp"] = block_timestamp
    timer.stop()

    timer.start("depth")
    for pool in snapshot_pools:
        compute_depth(pool, prices)
    meta["depth_flags"] = depth_flag_counts(snapshot_pools)
    timer.stop()

    timer.start("write_snapshot")
    snapshot_tokens = []
    for address in sorted(tokens_used_by(snapshot_pools)):
        snapshot_tokens.append(tokens_by_address[address])
    snapshot_path = args.out
    if snapshot_path is None:
        snapshot_path = default_snapshot_path(block)
    write_snapshot(snapshot_path, block, block_timestamp, snapshot_tokens, snapshot_pools)
    timer.stop()

    at_min = pools_at_least(snapshot_pools, args.min_weth)
    meta["pools_in_snapshot"] = len(snapshot_pools)
    meta["pools_in_snapshot_by_dex"] = count_by_dex(snapshot_pools)
    meta["tokens_in_snapshot"] = len(snapshot_tokens)
    meta["value_table"] = value_table(snapshot_pools)
    meta["depth_table"] = depth_table(snapshot_pools)
    meta["summary_min_weth"] = format_weth(args.min_weth)
    meta["summary_pools_by_dex"] = count_by_dex(at_min)
    meta["summary_v3_pools_by_fee_bps"] = count_v3_by_fee_bps(at_min)
    meta["summary_tokens"] = len(tokens_used_by(at_min))

    total_seconds = time.perf_counter() - run_start
    rpc_wait = direct.seconds + log_fetcher.rpc_seconds + client.rpc_seconds
    meta["rpc"] = {
        "requests": direct.requests + log_fetcher.rpc_requests + client.rpc_requests,
        "log_requests": log_fetcher.rpc_requests,
        "multicall_requests": client.rpc_requests,
        "retries": log_fetcher.retries + client.retries,
        "calls_failed_after_retries": client.failed_calls,
        "wait_seconds": round(rpc_wait, 3),
        "wait_share": round(rpc_wait / total_seconds, 3),
    }
    meta["stage_seconds"] = timer.seconds
    meta["total_seconds"] = round(total_seconds, 3)
    write_json(meta_path_for(snapshot_path), meta, 2)
    logger.info("wrote %s", snapshot_path)
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
