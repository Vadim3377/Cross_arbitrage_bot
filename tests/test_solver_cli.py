"""The solver must always explain a failure: non-zero exit and a message on stderr.

Runs the built binary, so these tests skip until `make build` has run.
"""

import json
import subprocess
from pathlib import Path

import pytest

from fetcher import snapshot_file
from oracle.brute import find_start
from random_snapshot import random_case

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "solver" / "build"
DATA_DIR = ROOT / "data"


def find_solver() -> Path | None:
    for name in ("solver", "solver.exe"):
        candidate = BUILD_DIR / name
        if candidate.is_file():
            return candidate
    return None


SOLVER = find_solver()

if SOLVER is None:
    pytest.skip("solver not built yet (run make build)", allow_module_level=True)


def run_solver(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([str(SOLVER)] + args, capture_output=True, text=True, timeout=60)


def test_missing_snapshot_fails_loudly():
    result = run_solver([str(DATA_DIR / "snapshot_does_not_exist.json")])
    assert result.returncode != 0
    assert "snapshot not found" in result.stderr


def test_directory_instead_of_snapshot_fails_loudly():
    result = run_solver([str(DATA_DIR)])
    assert result.returncode != 0
    assert "not a regular file" in result.stderr


def test_invalid_json_fails_loudly(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    result = run_solver([str(bad)])
    assert result.returncode != 0
    assert "error:" in result.stderr


def test_no_arguments_prints_usage():
    result = run_solver([])
    assert result.returncode != 0
    assert "usage:" in result.stderr


def test_committed_snapshot_prints_counts():
    snapshots = []
    for path in snapshot_file.snapshot_paths(DATA_DIR):
        snapshots.append(path)
    if len(snapshots) == 0:
        pytest.skip("no snapshots in data/")
    result = run_solver([str(snapshots[-1])])
    assert result.returncode == 0, result.stderr
    assert "pools:" in result.stdout


def ambiguous_snapshot() -> dict:
    """Two tokens share the symbol "WETH", as on mainnet (spam tokens)."""
    tokens = []
    for index in range(3):
        tokens.append({"address": f"0x{index + 1:040x}", "symbol": "WETH", "decimals": 18})
    tokens[2]["symbol"] = "USDC"
    pool = {
        "address": "0x" + "f" * 40, "dex": "test", "model": "v2",
        "token0": tokens[0]["address"], "token1": tokens[2]["address"],
        "reserve0": "1000", "reserve1": "1000", "fee_bps": 30,
        "value_weth": "5.000000000000000000",
        "depth_1pct_weth": ["5.000000000000000000", "5.000000000000000000"],
    }
    return {"chain_id": 1, "block": 1, "fetched_at_utc": "test", "tokens": tokens, "pools": [pool]}


def test_ambiguous_start_symbol_fails_loudly(tmp_path: Path):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(ambiguous_snapshot()), encoding="utf-8")
    result = run_solver(["dfs", "--snapshot", str(path), "--start", "WETH", "--k", "2"])
    assert result.returncode != 0
    assert "pass the token address" in result.stderr
    with pytest.raises(ValueError, match="pass the token address"):
        find_start(ambiguous_snapshot(), "WETH")


def test_start_by_address_ignores_letter_case(tmp_path: Path):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(ambiguous_snapshot()), encoding="utf-8")
    address = "0x" + "0" * 39 + "1"
    result = run_solver(["dfs", "--snapshot", str(path), "--start", address.upper().replace("0X", "0x"), "--k", "2"])
    assert result.returncode == 0, result.stderr
    assert find_start(ambiguous_snapshot(), address) == 0


def test_gzip_snapshot_gives_the_same_cycles(tmp_path: Path):
    """A .json.gz snapshot is read like the plain file, by the solver and by
    the Python loader (fetcher/snapshot_file.py)."""
    snapshot, _, _, _ = random_case(7)
    plain = tmp_path / "snapshot.json"
    plain.write_text(json.dumps(snapshot), encoding="utf-8")
    packed = snapshot_file.compress(plain, tmp_path / "snapshot.json.gz")
    assert snapshot_file.load(packed) == snapshot_file.load(plain) == snapshot
    outputs = []
    for path in (plain, packed):
        out = tmp_path / (path.name + ".cycles.json")
        result = run_solver(["dfs", "--snapshot", str(path), "--start", "WETH", "--k", "4", "--min-weth", "0",
                             "--min-depth", "0", "--all", "--runs", "1", "--out", str(out)])
        assert result.returncode == 0, result.stderr
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    assert len(json.loads(outputs[0])) > 0


def test_corrupt_gzip_fails_loudly(tmp_path: Path):
    path = tmp_path / "snapshot.json.gz"
    path.write_bytes(b"\x1f\x8b" + b"\x00" * 30)
    result = run_solver([str(path)])
    assert result.returncode != 0
    assert "error:" in result.stderr
