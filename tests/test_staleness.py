"""Staleness filter (fetcher/staleness.py): the rule itself, and the C++
solver and the Python oracle applying it identically on the real snapshot."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from bench.solvers import find_solver
from fetcher.staleness import SECONDS_PER_DAY, is_stale, parse_max_stale_days
from oracle.brute import WETH_ADDRESS, cycles_to_json, find_cycles, weth_to_wei

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "data" / "snapshot_26558577.json"
BLOCK_TS = 1_000_000_000


def test_rule():
    assert not is_stale(BLOCK_TS - 30 * SECONDS_PER_DAY, BLOCK_TS, 30)       # exactly 30 days: kept
    assert is_stale(BLOCK_TS - 30 * SECONDS_PER_DAY - 1, BLOCK_TS, 30)
    assert not is_stale(BLOCK_TS - 10**6, BLOCK_TS, None)                     # filter off
    assert not is_stale(None, BLOCK_TS, 30)                                   # unknown age: kept


def test_parse():
    assert parse_max_stale_days("off") is None
    assert parse_max_stale_days("7") == 7
    with pytest.raises(ValueError):
        parse_max_stale_days("-1")


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def run_solver(path: Path, max_stale_days: str, out: Path) -> str:
    solver = find_solver()
    result = subprocess.run([str(solver), "dfs", "--snapshot", str(path), "--k", "3", "--min-weth", "0",
                             "--min-depth", "0.1", "--max-stale-days", max_stale_days, "--runs", "1",
                             "--all", "--out", str(out)], capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("days", ["0", "7", "30", "off"])
def test_solver_matches_oracle(snapshot, tmp_path, days):
    stdout = run_solver(SNAPSHOT, days, tmp_path / "cycles.json")
    cpp = json.loads((tmp_path / "cycles.json").read_text(encoding="utf-8"))
    max_days = parse_max_stale_days(days)
    python = cycles_to_json(find_cycles(snapshot, WETH_ADDRESS, 3, 0, weth_to_wei("0.1"), max_days), snapshot)
    assert [(c["pools"], c["dirs"]) for c in cpp] == [(c["pools"], c["dirs"]) for c in python]

    expected = 0
    for pool in snapshot["pools"]:
        if is_stale(pool["last_update_ts"], snapshot["block_timestamp"], max_days):
            expected += 1
    if max_days is None:
        assert "stale filter: off;" in stdout
    else:
        assert int(re.search(r"excluded (\d+) pools", stdout).group(1)) == expected


def test_snapshot_without_timestamps_is_not_filtered(snapshot, tmp_path):
    old = dict(snapshot)
    del old["block_timestamp"]
    path = tmp_path / "old.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    stdout = run_solver(path, "0", tmp_path / "cycles.json")
    assert "stale filter: off (snapshot has no block_timestamp)" in stdout
