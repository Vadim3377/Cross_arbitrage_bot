"""The solver must always explain a failure: non-zero exit and a message on stderr.

Runs the built binary, so these tests skip until `make build` has run.
"""

import subprocess
from pathlib import Path

import pytest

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
    for path in sorted(DATA_DIR.glob("snapshot_*.json")):
        if not path.name.endswith(".meta.json"):
            snapshots.append(path)
    if len(snapshots) == 0:
        pytest.skip("no snapshots in data/")
    result = run_solver([str(snapshots[-1])])
    assert result.returncode == 0, result.stderr
    assert "pools:" in result.stdout
