"""Compact index of created pools, decoded once from the cached creation logs.

Decoding a creation log (ABI-decode the data, checksum three addresses) is
slow in Python: about 1.5 minutes for Uniswap V2's ~530,000 PairCreated
logs. The logs of past blocks never change, so each log only needs decoding
once. The decoded pools are kept next to the log cache as one short CSV
line per pool:

    block,log_index,pool,token0,token1,fee_bps,pair_index

plus a small state file recording how many bytes of the log cache have
been decoded. Each run decodes only the log lines appended since then.
The index is rebuilt from scratch if the log cache was reset or belongs to
a different query (identity mismatch), so it can never disagree with it.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fetcher import abi
from fetcher.config import PIPS_PER_BPS, V2_FEE_BPS
from fetcher.logs import replace_with_retry

logger = logging.getLogger(__name__)

NO_PAIR_INDEX = 0  # V3 pools have no factory index


@dataclass
class CreatedPool:
    """One pool as announced by its creation event."""

    block: int
    log_index: int
    address: str
    token0: str
    token1: str
    fee_bps: int
    # V2: allPairsLength right after this pair was created (1-based), used
    # by the integrity check. V3: NO_PAIR_INDEX.
    pair_index: int


def decode_v2_log(log: dict) -> CreatedPool:
    """PairCreated(token0 indexed, token1 indexed, pair, allPairsLength)."""
    topics = log["topics"]
    token0 = abi.address_from_topic(bytes.fromhex(topics[1][2:]))
    token1 = abi.address_from_topic(bytes.fromhex(topics[2][2:]))
    pair, index = abi.decode_pair_created_data(bytes.fromhex(log["data"][2:]))
    return CreatedPool(log["block"], log["index"], pair, token0, token1, V2_FEE_BPS, index)


def decode_v3_log(log: dict) -> CreatedPool:
    """PoolCreated(token0 indexed, token1 indexed, fee indexed, tickSpacing, pool)."""
    topics = log["topics"]
    token0 = abi.address_from_topic(bytes.fromhex(topics[1][2:]))
    token1 = abi.address_from_topic(bytes.fromhex(topics[2][2:]))
    fee_pips = int(topics[3], 16)
    _tick_spacing, pool = abi.decode_pool_created_data(bytes.fromhex(log["data"][2:]))
    return CreatedPool(log["block"], log["index"], pool, token0, token1, fee_pips // PIPS_PER_BPS, NO_PAIR_INDEX)


def row_to_text(pool: CreatedPool) -> str:
    fields = [
        str(pool.block), str(pool.log_index), pool.address, pool.token0,
        pool.token1, str(pool.fee_bps), str(pool.pair_index),
    ]
    return ",".join(fields)


def row_from_text(line: str) -> CreatedPool:
    fields = line.split(",")
    return CreatedPool(
        block=int(fields[0]),
        log_index=int(fields[1]),
        address=fields[2],
        token0=fields[3],
        token1=fields[4],
        fee_bps=int(fields[5]),
        pair_index=int(fields[6]),
    )


def read_state(state_path: Path) -> dict | None:
    if not state_path.exists():
        return None
    with open(state_path, encoding="utf-8") as file:
        return json.load(file)


def write_state(state_path: Path, identity: dict, logs_bytes: int) -> None:
    temporary = state_path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump({"identity": identity, "logs_bytes": logs_bytes}, file)
    replace_with_retry(temporary, state_path)


def read_rows(index_path: Path) -> list[CreatedPool]:
    """Rows already in the index, without duplicates (a crash between
    appending rows and saving the state can repeat a few)."""
    rows: list[CreatedPool] = []
    seen: set[tuple[int, int]] = set()
    with open(index_path, encoding="utf-8") as file:
        for line in file:
            row = row_from_text(line.rstrip("\n"))
            key = (row.block, row.log_index)
            if key in seen:
                continue
            seen.add(key)
            rows.append(row)
    return rows


def read_new_log_lines(logs_path: Path, offset: int) -> tuple[list[str], int]:
    """Complete lines appended to the log cache after byte `offset`, and the
    offset just past the last complete line (a half-written last line is
    left for the next run)."""
    with open(logs_path, "rb") as file:
        file.seek(offset)
        tail = file.read()
    end = tail.rfind(b"\n") + 1
    lines = tail[:end].decode("utf-8").splitlines()
    return lines, offset + end


def update_pool_index(
    cache_dir: Path, name: str, identity: dict, decode: Callable[[dict], CreatedPool]
) -> tuple[list[CreatedPool], int]:
    """Every pool in the log cache, oldest first, and how many were decoded now."""
    logs_path = cache_dir / f"{name}.logs.jsonl"
    index_path = cache_dir / f"{name}.index.csv"
    state_path = cache_dir / f"{name}.index.json"

    state = read_state(state_path)
    offset = 0
    rows: list[CreatedPool] = []
    usable = (
        state is not None
        and state["identity"] == identity
        and index_path.exists()
        and logs_path.stat().st_size >= state["logs_bytes"]
    )
    if usable:
        offset = state["logs_bytes"]
        rows = read_rows(index_path)
    else:
        logger.info("%s: building pool index from the log cache", name)
        index_path.write_text("", encoding="utf-8")

    seen: set[tuple[int, int]] = set()
    for row in rows:
        seen.add((row.block, row.log_index))

    lines, new_offset = read_new_log_lines(logs_path, offset)
    decoded = 0
    with open(index_path, "a", encoding="utf-8", newline="\n") as file:
        for line in lines:
            log = json.loads(line)
            key = (log["block"], log["index"])
            if key in seen:
                continue
            seen.add(key)
            row = decode(log)
            rows.append(row)
            file.write(row_to_text(row) + "\n")
            decoded += 1
    write_state(state_path, identity, new_offset)

    rows.sort(key=lambda row: (row.block, row.log_index))
    return rows, decoded
