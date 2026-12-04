"""Pool index and tracked-pool selection, without a network.

The index must always agree with the log cache it was built from: same
pools, decoded once, rebuilt if the cache was reset. Tracked selection must
keep exactly the snapshot's pools plus pools created after it.
"""

import json
from pathlib import Path

import pytest
from eth_abi import encode
from eth_utils import to_checksum_address

from fetcher.discover import select_tracked
from fetcher.models import PairRef
from fetcher.pool_index import decode_v2_log, update_pool_index
from fetcher.v2 import v2_refs_from_index

IDENTITY = {"address": "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f", "topic": "0xab", "from_block": 1}


def address(number: int) -> str:
    return to_checksum_address(f"0x{number:040x}")


def topic_for(addr: str) -> str:
    return "0x" + "00" * 12 + addr[2:].lower()


def pair_created_log(block: int, index: int) -> dict:
    """A PairCreated log for pair number `index` (tokens and pair made up)."""
    data = encode(["address", "uint256"], [address(10_000 + index), index])
    return {
        "block": block,
        "index": 0,
        "topics": ["0x" + "11" * 32, topic_for(address(2 * index)), topic_for(address(2 * index + 1))],
        "data": "0x" + data.hex(),
    }


def append_logs(cache_dir: Path, logs: list[dict]) -> None:
    with open(cache_dir / "test.logs.jsonl", "a", encoding="utf-8") as file:
        for log in logs:
            file.write(json.dumps(log) + "\n")


def test_decodes_only_new_lines(tmp_path: Path):
    append_logs(tmp_path, [pair_created_log(100 + i, i + 1) for i in range(5)])
    rows, decoded = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert decoded == 5
    assert [row.pair_index for row in rows] == [1, 2, 3, 4, 5]
    assert rows[0].address == address(10_001)

    append_logs(tmp_path, [pair_created_log(200, 6), pair_created_log(201, 7)])
    rows, decoded = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert decoded == 2
    assert [row.pair_index for row in rows] == [1, 2, 3, 4, 5, 6, 7]

    rows, decoded = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert decoded == 0
    assert len(rows) == 7


def test_duplicate_logs_are_indexed_once(tmp_path: Path):
    """The log cache can repeat a chunk after a crash; the index must not."""
    log = pair_created_log(100, 1)
    append_logs(tmp_path, [log, log])
    rows, _ = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert len(rows) == 1


def test_rebuilt_when_cache_is_reset_or_for_another_query(tmp_path: Path):
    append_logs(tmp_path, [pair_created_log(100 + i, i + 1) for i in range(5)])
    update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)

    # Cache reset (shorter than what the index has read): rebuild.
    (tmp_path / "test.logs.jsonl").write_text("", encoding="utf-8")
    append_logs(tmp_path, [pair_created_log(300, 1)])
    rows, decoded = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert decoded == 1 and len(rows) == 1

    # Different query: rebuild.
    other = dict(IDENTITY, from_block=2)
    rows, decoded = update_pool_index(tmp_path, "test", other, decode_v2_log)
    assert decoded == 1 and len(rows) == 1


def test_half_written_last_line_waits_for_next_run(tmp_path: Path):
    append_logs(tmp_path, [pair_created_log(100, 1)])
    with open(tmp_path / "test.logs.jsonl", "a", encoding="utf-8") as file:
        file.write('{"block": 1')
    rows, _ = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    assert len(rows) == 1


def test_integrity_check_still_applies(tmp_path: Path):
    append_logs(tmp_path, [pair_created_log(100, 1), pair_created_log(101, 3)])
    rows, _ = update_pool_index(tmp_path, "test", IDENTITY, decode_v2_log)
    with pytest.raises(RuntimeError, match="not exactly"):
        v2_refs_from_index("uniswap_v2", rows, 2)
    with pytest.raises(RuntimeError, match="allPairsLength"):
        v2_refs_from_index("uniswap_v2", rows, 3)


def test_tracked_is_snapshot_pools_plus_new_ones():
    refs = []
    created_block = {}
    for number, block in [(1, 50), (2, 60), (3, 70), (4, 120), (5, 130)]:
        ref = PairRef(address(number), "uniswap_v2", address(100), address(200), 30)
        refs.append(ref)
        created_block[ref.address] = block
    in_snapshot = {address(2)}
    tracked, new_pools = select_tracked(refs, created_block, 100, in_snapshot)
    assert [ref.address for ref in tracked] == [address(2), address(4), address(5)]
    assert new_pools == 2
