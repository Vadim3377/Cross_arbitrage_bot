"""Pool-creation events via eth_getLogs, chunked and cached.

Every pool a factory ever created is announced by one event, so reading
those events from the factory's deployment block to the pinned block lists
every pool exactly once.

RPCs cap each eth_getLogs request (Infura: at most 10,000 results), so the
block range is adaptive: it starts wide, shrinks when a request is refused
or times out, and doubles again after a few successes in a row.

Raw logs are appended to data/cache/ as they arrive. Logs of past blocks
never change, so an interrupted run resumes where it stopped and a later
run only fetches the blocks added since (it does not matter which
provider fetched the cached part).
"""

import json
import logging
import re
import time
from pathlib import Path

import requests
from web3 import Web3

from fetcher.redact import redact

logger = logging.getLogger(__name__)

BACKOFF_BASE_SECONDS = 1.0
PROGRESS_EVERY_CHUNKS = 20

# Error messages that mean "ask for fewer blocks", as worded by common RPCs.
# Infura: code -32005, "query returned more than 10000 results".
SIZE_ERROR_MARKERS = [
    "-32005",
    "range",
    "too many",
    "limit",
    "exceed",
    "results",
    "response size",
    "query returned more than",
]
TIMEOUT_MARKERS = ["timed out", "timeout"]
RATE_LIMIT_MARKERS = ["429 client error", "too many requests", "rate limit", "rate-limit"]

# Infura suggests a range that fits: "Try with this block range [0x9a8b2c, 0x9ab5e1]."
SUGGESTED_RANGE = re.compile(r"\[(0x[0-9a-fA-F]+),\s*(0x[0-9a-fA-F]+)\]")
# Some plans cap the block span instead: "range 15623 exceeds limit of 10000".
STATED_LIMIT = re.compile(r"limit of (\d+)")

RENAME_ATTEMPTS = 5
RENAME_WAIT_SECONDS = 0.2


def is_rate_limited(error: Exception) -> bool:
    message = str(error).lower()
    for marker in RATE_LIMIT_MARKERS:
        if marker in message:
            return True
    return False


def is_size_error(error: Exception) -> bool:
    """Rate limiting also says "limit" / "too many"; it needs a wait, not a
    smaller range, so it is excluded first (after Infura's explicit code)."""
    if "-32005" in str(error):
        return True
    if is_rate_limited(error):
        return False
    message = str(error).lower()
    for marker in SIZE_ERROR_MARKERS:
        if marker in message:
            return True
    return False


def is_timeout(error: Exception) -> bool:
    if isinstance(error, requests.exceptions.Timeout):
        return True
    message = str(error).lower()
    for marker in TIMEOUT_MARKERS:
        if marker in message:
            return True
    return False


def suggested_range(error: Exception) -> int | None:
    """Number of blocks in the range the RPC suggests, if it suggests one."""
    match = SUGGESTED_RANGE.search(str(error))
    if match is None:
        return None
    first = int(match.group(1), 16)
    last = int(match.group(2), 16)
    if last < first:
        return None
    return last - first + 1


def stated_block_limit(error: Exception) -> int | None:
    """The block-span cap the RPC states in its refusal, if it states one."""
    match = STATED_LIMIT.search(str(error))
    if match is None:
        return None
    limit = int(match.group(1))
    if limit < 1:
        return None
    return limit


def smaller_range(error: Exception, current: int) -> int:
    """The next range after a size error: the RPC's suggested range, else
    its stated block limit, else half (each only if actually smaller)."""
    suggestion = suggested_range(error)
    if suggestion is not None and suggestion < current:
        return suggestion
    limit = stated_block_limit(error)
    if limit is not None and limit < current:
        return limit
    return max(1, current // 2)


def raw_log_to_json(log) -> dict:
    """The parts of a log we need, as plain JSON (hex strings, ints)."""
    topics = []
    for topic in log["topics"]:
        topics.append("0x" + bytes(topic).hex())
    return {
        "block": log["blockNumber"],
        "index": log["logIndex"],
        "topics": topics,
        "data": "0x" + bytes(log["data"]).hex(),
    }


def verify_deploy_block(w3: Web3, address: str, block: int) -> None:
    """A contract is deployed at `block` exactly when it has no code one block
    earlier and has code at `block`. Scanning from a later block would miss
    pools; from an earlier one would only waste requests."""
    before = w3.eth.get_code(address, block_identifier=block - 1)
    at = w3.eth.get_code(address, block_identifier=block)
    if len(before) != 0 or len(at) == 0:
        raise RuntimeError(
            f"{address} is not deployed at block {block} "
            f"(code size {len(before)} before, {len(at)} at)"
        )


def new_source_stats() -> dict:
    return {"get_logs_calls": 0, "retries": 0, "range_shrinks": 0, "logs_fetched": 0, "seconds": 0.0}


class LogFetcher:
    """Fetches one event type from one contract, with an adaptive range and a cache.

    Counters per source (calls, retries, logs, seconds waiting) and in total
    feed the benchmark meta file.
    """

    def __init__(self, w3: Web3, cache_dir: Path, initial_range: int, max_range: int,
                 grow_after: int, max_retries: int) -> None:
        self.w3 = w3
        self.cache_dir = cache_dir
        self.initial_range = initial_range
        self.max_range = max_range
        self.grow_after = grow_after
        self.max_retries = max_retries
        # Lowered to the RPC's stated block limit once it names one, so the
        # range never grows back into a request that is sure to be refused.
        self.range_ceiling = max_range
        self.rpc_requests = 0
        self.retries = 0
        self.rpc_seconds = 0.0
        self.sources: dict[str, dict] = {}

    def update(self, name: str, address: str, topic: str, from_block: int, to_block: int) -> "LogCache":
        """Make sure the cache holds every matching log up to to_block.

        Returns the cache rather than the logs: decoding all of them on every
        run is slow, so callers read them through fetcher.pool_index, which
        only decodes what was added since its last run.
        """
        if name not in self.sources:
            self.sources[name] = new_source_stats()
        cache = LogCache(self.cache_dir, name, address, topic, from_block)
        next_block = cache.last_block + 1
        if next_block < from_block:
            next_block = from_block
        if next_block <= to_block:
            logger.info("%s: fetching logs for blocks %d..%d", name, next_block, to_block)
            self._fetch_range(cache, self.sources[name], address, topic, next_block, to_block)
        return cache

    def _fetch_range(self, cache: "LogCache", stats: dict, address: str, topic: str, start: int, end: int) -> None:
        """Walk [start, end] in chunks, adapting the chunk size as we go.

        Size error -> shrink (to the RPC's suggestion or stated limit, else
                      half); a stated limit also becomes the ceiling.
        Timeout    -> halve (a wide range can be slow to scan).
        Other      -> retry the same chunk with backoff, up to max_retries in a row.
        """
        chunk = min(self.initial_range, self.range_ceiling)
        successes_in_row = 0
        failures_in_row = 0
        chunks_done = 0
        while start <= end:
            chunk_end = min(start + chunk - 1, end)
            try:
                logs = self._get_logs(stats, address, topic, start, chunk_end)
            except Exception as error:
                successes_in_row = 0
                if chunk > 1 and is_size_error(error):
                    limit = stated_block_limit(error)
                    if limit is not None and limit < self.range_ceiling:
                        self.range_ceiling = limit
                    chunk = smaller_range(error, chunk)
                    stats["range_shrinks"] += 1
                    logger.info("range too large, now %d blocks: %s", chunk, redact(str(error))[:160])
                    continue
                if chunk > 1 and is_timeout(error):
                    chunk = chunk // 2
                    stats["range_shrinks"] += 1
                    logger.info("getLogs timed out, range now %d blocks", chunk)
                    continue
                failures_in_row += 1
                if failures_in_row > self.max_retries:
                    raise
                self.retries += 1
                stats["retries"] += 1
                logger.warning("getLogs %d..%d failed, retrying: %s", start, chunk_end, redact(str(error))[:200])
                time.sleep(BACKOFF_BASE_SECONDS * (2 ** (failures_in_row - 1)))
                continue
            failures_in_row = 0
            cache.append(logs, chunk_end)
            stats["logs_fetched"] += len(logs)
            start = chunk_end + 1
            chunks_done += 1
            successes_in_row += 1
            if successes_in_row >= self.grow_after:
                chunk = min(chunk * 2, self.range_ceiling)
                successes_in_row = 0
            if chunks_done % PROGRESS_EVERY_CHUNKS == 0:
                logger.info("logs progress: up to block %d of %d (range %d)", chunk_end, end, chunk)

    def _get_logs(self, stats: dict, address: str, topic: str, start: int, end: int) -> list[dict]:
        """Exactly one eth_getLogs request; errors go to the caller to decide."""
        self.rpc_requests += 1
        stats["get_logs_calls"] += 1
        request_start = time.perf_counter()
        try:
            raw = self.w3.eth.get_logs({
                "address": address,
                "topics": [topic],
                "fromBlock": start,
                "toBlock": end,
            })
        finally:
            elapsed = time.perf_counter() - request_start
            self.rpc_seconds += elapsed
            stats["seconds"] += elapsed
        logs = []
        for log in raw:
            logs.append(raw_log_to_json(log))
        return logs


def cached_last_block(cache_dir: Path, name: str, address: str, topic: str, from_block: int) -> int | None:
    """Last block fully cached for this query, or None if there is no usable
    cache (missing, or written for a different contract/event/start)."""
    logs_path = cache_dir / f"{name}.logs.jsonl"
    progress_path = cache_dir / f"{name}.progress.json"
    if not progress_path.exists() or not logs_path.exists():
        return None
    with open(progress_path, encoding="utf-8") as file:
        progress = json.load(file)
    identity = {"address": address, "topic": topic, "from_block": from_block}
    if progress.get("identity") != identity:
        return None
    return progress["last_block"]


class LogCache:
    """Append-only JSON-lines file of raw logs plus a progress file.

    The progress file records the last block fully fetched and what was
    being fetched (contract, event, start block); if those differ the cache
    is ignored, so a stale cache can never mix into a different query.
    """

    def __init__(self, cache_dir: Path, name: str, address: str, topic: str, from_block: int) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.logs_path = cache_dir / f"{name}.logs.jsonl"
        self.progress_path = cache_dir / f"{name}.progress.json"
        self.identity = {"address": address, "topic": topic, "from_block": from_block}
        self.last_block = from_block - 1
        self._open(cache_dir, name)

    def _open(self, cache_dir: Path, name: str) -> None:
        last_block = cached_last_block(
            cache_dir, name, self.identity["address"], self.identity["topic"], self.identity["from_block"]
        )
        if last_block is None:
            logger.info("no usable cache %s; starting from the deployment block", self.logs_path.name)
            self._reset()
            return
        self.last_block = last_block
        logger.info("cache %s resumes after block %d", self.logs_path.name, self.last_block)

    def _reset(self) -> None:
        self.logs_path.write_text("", encoding="utf-8")
        self._write_progress()

    def _write_progress(self) -> None:
        temporary = self.progress_path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump({"identity": self.identity, "last_block": self.last_block}, file)
        replace_with_retry(temporary, self.progress_path)

    def append(self, logs: list[dict], last_block: int) -> None:
        """Logs first, progress second: a crash in between can only cause
        duplicates (removed in load), never a gap."""
        with open(self.logs_path, "a", encoding="utf-8") as file:
            for log in logs:
                file.write(json.dumps(log) + "\n")
        self.last_block = last_block
        self._write_progress()

    def load(self) -> list[dict]:
        seen: set[tuple[int, int]] = set()
        logs: list[dict] = []
        with open(self.logs_path, encoding="utf-8") as file:
            for line in file:
                log = json.loads(line)
                key = (log["block"], log["index"])
                if key in seen:
                    continue
                seen.add(key)
                logs.append(log)
        return logs


def replace_with_retry(source: Path, target: Path) -> None:
    """Atomic rename, retried briefly: on Windows a virus scanner or file
    indexer can hold the target open for a moment (WinError 5)."""
    for attempt in range(RENAME_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt + 1 == RENAME_ATTEMPTS:
                raise
            time.sleep(RENAME_WAIT_SECONDS)
