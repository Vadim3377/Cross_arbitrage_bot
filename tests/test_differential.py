"""C++ DFS vs Python brute force: the cycle sets must be identical.

The oracle is simple enough to trust by reading it; the C++ solver is fast
but harder to inspect. Agreement on real data and on hundreds of random
graphs is the evidence that the C++ enumeration is correct.

Runs the built binary, so these tests skip until `make build` has run.
"""

import json
import subprocess
from pathlib import Path

import pytest

from oracle.brute import WETH_ADDRESS, cycles_to_json, find_cycles, weth_to_wei
from random_snapshot import random_case

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "solver" / "build"
DATA_DIR = ROOT / "data"
SUM_W_TOLERANCE = 1e-12
RANDOM_SEEDS = range(200)


def find_solver() -> Path | None:
    for name in ("solver", "solver.exe"):
        candidate = BUILD_DIR / name
        if candidate.is_file():
            return candidate
    return None


def latest_snapshot() -> Path | None:
    snapshots = []
    for path in sorted(DATA_DIR.glob("snapshot_*.json")):
        if not path.name.endswith(".meta.json"):
            snapshots.append(path)
    if len(snapshots) == 0:
        return None
    return snapshots[-1]


SOLVER = find_solver()

if SOLVER is None:
    pytest.skip("solver not built yet (run make build)", allow_module_level=True)


def solver_cycles(snapshot_path: Path, start: str, k: int, min_weth: str, min_depth: str, out_path: Path) -> list[dict]:
    command = [
        str(SOLVER), "dfs",
        "--snapshot", str(snapshot_path),
        "--start", start,
        "--k", str(k),
        "--min-weth", min_weth,
        "--min-depth", min_depth,
        "--out", str(out_path),
        "--all",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stderr
    with open(out_path, encoding="utf-8") as file:
        return json.load(file)


def oracle_cycles(snapshot: dict, start: str, k: int, min_weth: str, min_depth: str) -> list[dict]:
    cycles = find_cycles(snapshot, start, k, weth_to_wei(min_weth), weth_to_wei(min_depth))
    return cycles_to_json(cycles, snapshot)


@pytest.fixture(scope="module")
def real_snapshot() -> tuple[Path, dict]:
    """Loaded once: the real snapshot is large."""
    snapshot_path = latest_snapshot()
    if snapshot_path is None:
        pytest.skip("no snapshots in data/")
    with open(snapshot_path, encoding="utf-8") as file:
        return snapshot_path, json.load(file)


def assert_same_cycles(cpp: list[dict], python: list[dict]) -> None:
    """Both lists are in canonical order, so they must match item by item."""
    assert len(cpp) == len(python)
    for cpp_cycle, python_cycle in zip(cpp, python):
        assert cpp_cycle["pools"] == python_cycle["pools"]
        assert cpp_cycle["dirs"] == python_cycle["dirs"]
        assert cpp_cycle["tokens"] == python_cycle["tokens"]
        difference = abs(cpp_cycle["sum_w"] - python_cycle["sum_w"])
        assert difference <= SUM_W_TOLERANCE, (cpp_cycle, python_cycle)


@pytest.mark.parametrize("min_weth, min_depth", [("1", "1"), ("1", "10"), ("10", "1")])
@pytest.mark.parametrize("k", [2, 3, 4])
def test_real_snapshot(k: int, min_weth: str, min_depth: str, real_snapshot, tmp_path: Path):
    snapshot_path, snapshot = real_snapshot
    # By address: the real snapshot also holds spam tokens named "WETH".
    cpp = solver_cycles(snapshot_path, WETH_ADDRESS, k, min_weth, min_depth, tmp_path / "cycles.json")
    python = oracle_cycles(snapshot, WETH_ADDRESS, k, min_weth, min_depth)
    assert len(python) > 0, "real snapshot should contain cycles"
    assert_same_cycles(cpp, python)


@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_random_graph(seed: int, tmp_path: Path):
    snapshot, k, min_weth, min_depth = random_case(seed)
    snapshot_path = tmp_path / "snapshot.json"
    with open(snapshot_path, "w", encoding="utf-8") as file:
        json.dump(snapshot, file)
    cpp = solver_cycles(snapshot_path, "WETH", k, min_weth, min_depth, tmp_path / "cycles.json")
    python = oracle_cycles(snapshot, "WETH", k, min_weth, min_depth)
    assert_same_cycles(cpp, python)
