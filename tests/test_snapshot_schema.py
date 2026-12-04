"""Checks every committed snapshot matches the format the C++ solver expects.

Benchmarks are reproduced from committed snapshots without RPC, so a malformed
snapshot would silently break them. These tests need no network.
"""

import json
from pathlib import Path

import pytest
from web3 import Web3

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
}
V3_EXTRA_KEYS = {"sqrt_price_x96", "liquidity", "tick"}

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def snapshot_paths() -> list[Path]:
    paths = []
    for path in sorted(DATA_DIR.glob("snapshot_*.json")):
        if not path.name.endswith(".meta.json"):
            paths.append(path)
    return paths


def load(path: Path) -> dict:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def is_positive_decimal_string(value: object) -> bool:
    """Reserves must be strings of digits so no JSON parser turns them into floats."""
    if not isinstance(value, str) or not value.isdigit():
        return False
    return int(value) > 0


SNAPSHOTS = snapshot_paths()

if len(SNAPSHOTS) == 0:
    pytest.skip("no snapshots in data/ yet", allow_module_level=True)


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_top_level(path: Path):
    snapshot = load(path)
    assert set(snapshot.keys()) == {"chain_id", "block", "fetched_at_utc", "tokens", "pools"}
    assert snapshot["chain_id"] == CHAIN_ID
    assert isinstance(snapshot["block"], int)
    assert path.name == f"snapshot_{snapshot['block']}.json"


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
        if pool["model"] == MODEL_V2:
            check_v2_pool(pool)
        elif pool["model"] == MODEL_V3_VIRTUAL:
            check_v3_pool(pool)
        else:
            pytest.fail(f"unknown model {pool['model']!r}")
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
    assert set(pool.keys()) == BASE_POOL_KEYS | V3_EXTRA_KEYS
    assert pool["dex"] == V3_DEX_NAME
    assert pool["fee_bps"] in allowed_fees
    assert is_positive_decimal_string(pool["sqrt_price_x96"])
    assert is_positive_decimal_string(pool["liquidity"])
    assert isinstance(pool["tick"], int)


@pytest.mark.parametrize("path", SNAPSHOTS, ids=lambda path: path.name)
def test_meta_file_matches(path: Path):
    snapshot = load(path)
    meta_path = path.with_name(f"snapshot_{snapshot['block']}.meta.json")
    assert meta_path.exists(), "every snapshot needs its benchmark meta file"
    meta = load(meta_path)
    assert meta["block"] == snapshot["block"]
    assert meta["pools_after_filter"] == len(snapshot["pools"])
