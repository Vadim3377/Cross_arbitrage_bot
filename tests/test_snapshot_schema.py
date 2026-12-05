"""Checks every committed snapshot matches the format the C++ solver expects.

Benchmarks are reproduced from committed snapshots without RPC, so a malformed
snapshot would silently break them. These tests need no network.
"""

from functools import lru_cache
from pathlib import Path

import pytest
from web3 import Web3

from fetcher import snapshot_file
from oracle.brute import weth_to_wei
from fetcher.config import (
    CHAIN_ID,
    DEX_NAMES,
    MODEL_V2,
    MODEL_V3_VIRTUAL,
    PIPS_PER_BPS,
    V2_FEE_BPS,
    V3_DEX_NAME,
    V3_FEE_TIERS,
)

BASE_POOL_KEYS = {
    "address", "dex", "model", "token0", "token1", "reserve0", "reserve1", "fee_bps",
    "value_weth", "depth_1pct_weth", "last_update_ts",
}
V3_EXTRA_KEYS = {"sqrt_price_x96", "liquidity", "tick", "tick_spacing"}
# A V3 pool has either tick data (and per-direction truncation flags) or the
# in-range-only flag, never both.
V3_TICK_DATA_KEYS = {"ticks", "tick_range_covered", "depth_truncated"}
V3_NO_TICK_DATA_KEYS = {"depth_in_range_only"}
SNAPSHOT_MIN_VALUE_WEI = 10**17

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def snapshot_paths() -> list[Path]:
    paths = []
    for path in snapshot_file.snapshot_paths(DATA_DIR):
        paths.append(path)
    return paths


@lru_cache(maxsize=None)
def load(path: Path) -> dict:
    """Cached: snapshots are large and every test reads the same file.
    Plain or gzip-compressed JSON."""
    return snapshot_file.load(path)


def is_positive_decimal_string(value: object) -> bool:
    """Reserves must be strings of digits so no JSON parser turns them into floats."""
    if not isinstance(value, str) or not value.isdigit():
        return False
    return int(value) > 0


def is_weth_decimal_string(value: object) -> bool:
    """value_weth is "<whole>.<18 digits>": exact wei, written in WETH units."""
    if not isinstance(value, str):
        return False
    parts = value.split(".")
    if len(parts) != 2:
        return False
    whole, fraction = parts
    return whole.isdigit() and fraction.isdigit() and len(fraction) == 18


SNAPSHOTS = snapshot_paths()

if len(SNAPSHOTS) == 0:
    pytest.skip("no snapshots in data/ yet", allow_module_level=True)


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_top_level(path: Path):
    snapshot = load(path)
    assert set(snapshot.keys()) == {"chain_id", "block", "block_timestamp", "fetched_at_utc", "tokens", "pools"}
    assert snapshot["chain_id"] == CHAIN_ID
    assert isinstance(snapshot["block"], int)
    assert isinstance(snapshot["block_timestamp"], int)
    assert path.name in (f"snapshot_{snapshot['block']}.json", f"snapshot_{snapshot['block']}.json.gz")


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_tokens(path: Path):
    tokens = load(path)["tokens"]
    addresses = set()
    for token in tokens:
        assert set(token.keys()) == {"address", "symbol", "decimals"}
        assert Web3.is_checksum_address(token["address"])
        assert isinstance(token["symbol"], str) and token["symbol"] != ""
        assert isinstance(token["decimals"], int) and 0 <= token["decimals"] <= 255
        addresses.add(token["address"])
    assert len(addresses) == len(tokens), "duplicate token address"


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_pools(path: Path):
    snapshot = load(path)
    token_addresses = set()
    for token in snapshot["tokens"]:
        token_addresses.add(token["address"])

    pool_addresses = set()
    for pool in snapshot["pools"]:
        assert Web3.is_checksum_address(pool["address"])
        assert pool["dex"] in DEX_NAMES
        assert pool["token0"] in token_addresses
        assert pool["token1"] in token_addresses
        assert int(pool["token0"], 16) < int(pool["token1"], 16), "pools sort token0 < token1"
        assert is_positive_decimal_string(pool["reserve0"])
        assert is_positive_decimal_string(pool["reserve1"])
        assert is_weth_decimal_string(pool["value_weth"])
        assert weth_to_wei(pool["value_weth"]) >= SNAPSHOT_MIN_VALUE_WEI
        assert len(pool["depth_1pct_weth"]) == 2
        for depth in pool["depth_1pct_weth"]:
            assert is_weth_decimal_string(depth)
        if pool["model"] == MODEL_V2:
            check_v2_pool(pool)
        elif pool["model"] == MODEL_V3_VIRTUAL:
            check_v3_pool(pool)
        else:
            pytest.fail(f"unknown model {pool['model']!r}")
        # Staleness filter input: a Unix time no later than the snapshot block.
        assert isinstance(pool["last_update_ts"], int)
        assert 0 < pool["last_update_ts"] <= snapshot["block_timestamp"]
        pool_addresses.add(pool["address"])
    assert len(pool_addresses) == len(snapshot["pools"]), "duplicate pool address"


def check_v2_pool(pool: dict) -> None:
    assert set(pool.keys()) == BASE_POOL_KEYS
    assert pool["dex"] != V3_DEX_NAME
    assert pool["fee_bps"] == V2_FEE_BPS


def check_v3_pool(pool: dict) -> None:
    allowed_fees = set()
    for fee in V3_FEE_TIERS:
        allowed_fees.add(fee // PIPS_PER_BPS)
    assert pool["dex"] == V3_DEX_NAME
    assert pool["fee_bps"] in allowed_fees
    assert is_positive_decimal_string(pool["sqrt_price_x96"])
    assert is_positive_decimal_string(pool["liquidity"])
    assert isinstance(pool["tick"], int)
    assert isinstance(pool["tick_spacing"], int) and pool["tick_spacing"] > 0
    if "ticks" in pool:
        assert set(pool.keys()) == BASE_POOL_KEYS | V3_EXTRA_KEYS | V3_TICK_DATA_KEYS
        check_tick_data(pool)
    else:
        assert set(pool.keys()) == BASE_POOL_KEYS | V3_EXTRA_KEYS | V3_NO_TICK_DATA_KEYS
        assert pool["depth_in_range_only"] is True


def check_tick_data(pool: dict) -> None:
    """Ticks are [tick, liquidityNet] integer strings, ascending, on the
    tick spacing grid, and inside the covered range."""
    lowest, highest = pool["tick_range_covered"]
    assert lowest <= pool["tick"] <= highest
    previous = None
    for tick_text, net_text in pool["ticks"]:
        tick = int(tick_text)
        int(net_text)
        assert tick % pool["tick_spacing"] == 0
        assert lowest <= tick <= highest
        if previous is not None:
            assert tick > previous
        previous = tick
    assert len(pool["depth_truncated"]) == 2
    for flag in pool["depth_truncated"]:
        assert isinstance(flag, bool)


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_meta_file_matches(path: Path):
    snapshot = load(path)
    meta_path = path.with_name(f"snapshot_{snapshot['block']}.meta.json")
    assert meta_path.exists(), "every snapshot needs its benchmark meta file"
    meta = load(meta_path)
    assert meta["block"] == snapshot["block"]
    assert meta["pools_in_snapshot"] == len(snapshot["pools"])
    # The snapshot keeps every pool worth >= 0.1 WETH, so that row describes it exactly.
    assert meta["value_table"]["0.1"]["total"] == len(snapshot["pools"])
    assert meta["value_table"]["0.1"]["tokens"] == len(snapshot["tokens"])
