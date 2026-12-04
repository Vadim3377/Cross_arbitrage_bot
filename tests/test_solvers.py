"""Every solver is checked against the plain DFS, which test_differential.py
already checks against the Python oracle.

  bf      every cycle it reports that runs through the start token within k
          hops must be one of the DFS's negative cycles
  dp      every walk it flags simple must be one of the DFS's negative
          cycles; its flag must be right; and it must be a lower bound: for
          each hop count h, if the DFS has a negative h-hop cycle, the DP
          reports an h-hop walk at least as cheap
  pruned  output must equal the DFS's negative cycles exactly
  auto    output must equal both the DFS's negative cycles and pruned's

Real data: the dev snapshot (data/dev/snapshot_dev.json, whitelist mode),
k = 2, 3, 4, at the default thresholds and with no thresholds at all (the
defaults leave no negative cycle in it). Random data: the 200 seeded graphs
of random_snapshot.py.

Runs the built binary, so these tests skip until `make build` has run.
"""

import json
import subprocess
from pathlib import Path

import pytest

from random_snapshot import random_case

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "solver" / "build"
DEV_SNAPSHOT = ROOT / "data" / "dev" / "snapshot_dev.json"
START_SYMBOL = "WETH"
RANDOM_SEEDS = range(200)
REAL_KS = [2, 3, 4]
# (min_weth, min_depth): the solver defaults, and no filtering.
REAL_THRESHOLDS = [("1", "1"), ("0", "0")]


def find_solver() -> Path | None:
    for name in ("solver", "solver.exe"):
        candidate = BUILD_DIR / name
        if candidate.is_file():
            return candidate
    return None


SOLVER = find_solver()

if SOLVER is None:
    pytest.skip("solver not built yet (run make build)", allow_module_level=True)


def run_solver(command: str, snapshot_path: Path, k: int, min_weth: str, min_depth: str,
               extra: list[str]) -> subprocess.CompletedProcess:
    args = [
        str(SOLVER), command,
        "--snapshot", str(snapshot_path),
        "--start", START_SYMBOL,
        "--k", str(k),
        "--min-weth", min_weth,
        "--min-depth", min_depth,
    ]
    return subprocess.run(args + extra, capture_output=True, text=True, timeout=600)


def solver_cycles(command: str, snapshot_path: Path, k: int, min_weth: str, min_depth: str,
                  out_path: Path) -> list[dict]:
    """dfs runs with --all, so callers see every cycle and filter themselves."""
    extra = ["--out", str(out_path)]
    if command == "dfs":
        extra.append("--all")
    result = run_solver(command, snapshot_path, k, min_weth, min_depth, extra)
    assert result.returncode == 0, result.stderr
    with open(out_path, encoding="utf-8") as file:
        return json.load(file)


def cycle_key(cycle: dict) -> tuple:
    return tuple(cycle["pools"]), tuple(cycle["dirs"])


def negative_only(cycles: list[dict]) -> list[dict]:
    negative = []
    for cycle in cycles:
        if cycle["sum_w"] < 0:
            negative.append(cycle)
    return negative


def start_address(snapshot_path: Path) -> str:
    with open(snapshot_path, encoding="utf-8") as file:
        snapshot = json.load(file)
    for token in snapshot["tokens"]:
        if token["symbol"] == START_SYMBOL:
            return token["address"]
    raise AssertionError("start token missing from snapshot")


def is_simple(cycle: dict) -> bool:
    """The DFS definition: >= 2 hops, no token twice (the start appears only
    at both ends), no pool twice."""
    tokens = cycle["tokens"]
    if len(cycle["pools"]) < 2:
        return False
    inner = tokens[1:-1]
    if tokens[0] in inner or len(set(inner)) != len(inner):
        return False
    return len(set(cycle["pools"])) == len(cycle["pools"])


def assert_same_cycle(found: dict, expected: dict) -> None:
    """Same cycle, same double: every solver sums sum_w left to right from
    the start token, starting at 0.0 (contract in solver/src/cycles.hpp),
    so any difference in sum_w is a bug."""
    assert found["tokens"] == expected["tokens"]
    assert found["sum_w"] == expected["sum_w"], (found, expected)


# --- The checks, shared by real and random data --------------------------------

def check_bf(snapshot_path: Path, k: int, min_weth: str, min_depth: str, dfs_negative: list[dict],
             tmp_path: Path) -> None:
    bf = solver_cycles("bf", snapshot_path, k, min_weth, min_depth, tmp_path / "bf.json")
    start = start_address(snapshot_path)
    by_key = {cycle_key(cycle): cycle for cycle in dfs_negative}
    for cycle in bf:
        assert cycle["sum_w"] < 0
        assert cycle["tokens"][0] == cycle["tokens"][-1]
        inner = cycle["tokens"][:-1]
        assert len(set(inner)) == len(inner), "predecessor cycles never repeat a token"
        if cycle["tokens"][0] == start and len(cycle["pools"]) <= k:
            assert cycle_key(cycle) in by_key, cycle
            assert_same_cycle(cycle, by_key[cycle_key(cycle)])


def check_dp(snapshot_path: Path, k: int, min_weth: str, min_depth: str, dfs_negative: list[dict],
             tmp_path: Path) -> None:
    dp = solver_cycles("dp", snapshot_path, k, min_weth, min_depth, tmp_path / "dp.json")
    by_key = {cycle_key(cycle): cycle for cycle in dfs_negative}
    dp_by_hops = {}
    for walk in dp:
        assert walk["sum_w"] < 0
        assert walk["simple"] == is_simple(walk), walk
        if walk["simple"]:
            assert cycle_key(walk) in by_key, walk
            assert_same_cycle(walk, by_key[cycle_key(walk)])
        dp_by_hops[len(walk["pools"])] = walk

    cheapest_dfs = {}
    for cycle in dfs_negative:
        hops = len(cycle["pools"])
        if hops not in cheapest_dfs or cycle["sum_w"] < cheapest_dfs[hops]:
            cheapest_dfs[hops] = cycle["sum_w"]
    for hops, cheapest in cheapest_dfs.items():
        assert hops in dp_by_hops, f"DFS has a negative {hops}-hop cycle, DP reported none"
        # Exact too: dp keeps a running minimum of sums added in the same
        # order, and rounding is monotonic (a <= b implies a + w <= b + w),
        # so the DP value can never round above the cycle it beats.
        assert dp_by_hops[hops]["sum_w"] <= cheapest


def check_pruned(snapshot_path: Path, k: int, min_weth: str, min_depth: str, dfs_negative: list[dict],
                 tmp_path: Path) -> None:
    pruned = solver_cycles("pruned", snapshot_path, k, min_weth, min_depth, tmp_path / "pruned.json")
    assert len(pruned) == len(dfs_negative)
    for found, expected in zip(pruned, dfs_negative):
        assert cycle_key(found) == cycle_key(expected)
        assert_same_cycle(found, expected)


def check_auto(snapshot_path: Path, k: int, min_weth: str, min_depth: str, dfs_negative: list[dict],
               tmp_path: Path) -> None:
    """auto runs one of the two DFS solvers; whichever it picks, the output
    must be identical to both."""
    auto = solver_cycles("auto", snapshot_path, k, min_weth, min_depth, tmp_path / "auto.json")
    pruned = solver_cycles("pruned", snapshot_path, k, min_weth, min_depth, tmp_path / "pruned.json")
    for reference in (dfs_negative, pruned):
        assert len(auto) == len(reference)
        for found, expected in zip(auto, reference):
            assert cycle_key(found) == cycle_key(expected)
            assert_same_cycle(found, expected)


CHECKS = {"bf": check_bf, "dp": check_dp, "pruned": check_pruned, "auto": check_auto}


# --- Real data -------------------------------------------------------------------

_dfs_cache: dict[tuple, list[dict]] = {}


def dev_dfs_negative(k: int, min_weth: str, min_depth: str, out_dir: Path) -> list[dict]:
    """The DFS's negative cycles on the dev snapshot, run once per case."""
    key = (k, min_weth, min_depth)
    if key not in _dfs_cache:
        cycles = solver_cycles("dfs", DEV_SNAPSHOT, k, min_weth, min_depth, out_dir / "dfs.json")
        _dfs_cache[key] = negative_only(cycles)
    return _dfs_cache[key]


@pytest.fixture(scope="module")
def dev_snapshot() -> Path:
    if not DEV_SNAPSHOT.is_file():
        pytest.skip("no dev snapshot: python -m fetcher.discover --mode whitelist --out data/dev/snapshot_dev.json")
    return DEV_SNAPSHOT


@pytest.mark.parametrize("solver", ["bf", "dp", "pruned", "auto"])
@pytest.mark.parametrize("min_weth, min_depth", REAL_THRESHOLDS)
@pytest.mark.parametrize("k", REAL_KS)
def test_dev_snapshot(solver: str, k: int, min_weth: str, min_depth: str, dev_snapshot: Path,
                      tmp_path: Path):
    dfs_negative = dev_dfs_negative(k, min_weth, min_depth, tmp_path)
    CHECKS[solver](dev_snapshot, k, min_weth, min_depth, dfs_negative, tmp_path)


# --- Random data -----------------------------------------------------------------

@pytest.mark.parametrize("solver", ["bf", "dp", "pruned", "auto"])
@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_random_graph(solver: str, seed: int, tmp_path: Path):
    snapshot, k, min_weth, min_depth = random_case(seed)
    snapshot_path = tmp_path / "snapshot.json"
    with open(snapshot_path, "w", encoding="utf-8") as file:
        json.dump(snapshot, file)
    dfs = solver_cycles("dfs", snapshot_path, k, min_weth, min_depth, tmp_path / "dfs.json")
    CHECKS[solver](snapshot_path, k, min_weth, min_depth, negative_only(dfs), tmp_path)


# --- Command line ----------------------------------------------------------------

def parse_counts(stdout: str) -> dict[str, str]:
    counts = {}
    for line in stdout.splitlines():
        name, _, value = line.partition(": ")
        counts[name] = value
    return counts


@pytest.mark.parametrize("solver, extra", [("dfs", ["--all"]), ("dfs", []), ("pruned", []), ("bf", []), ("dp", [])])
def test_count_only_matches_stored_counts(solver: str, extra: list[str], dev_snapshot: Path, tmp_path: Path):
    stored = run_solver(solver, dev_snapshot, 3, "0", "0", ["--out", str(tmp_path / "out.json")] + extra)
    counted = run_solver(solver, dev_snapshot, 3, "0", "0", ["--count-only"] + extra)
    assert stored.returncode == 0, stored.stderr
    assert counted.returncode == 0, counted.stderr
    stored_counts = parse_counts(stored.stdout)
    counted_counts = parse_counts(counted.stdout)
    assert counted_counts["cycles"] == stored_counts["cycles"]
    assert counted_counts["negative cycles"] == stored_counts["negative cycles"]
    assert counted_counts["output cycles"] == stored_counts["output cycles"]
    assert "output_ms: none (--count-only)" in counted.stdout
    with open(tmp_path / "out.json", encoding="utf-8") as file:
        assert len(json.load(file)) == int(stored_counts["output cycles"])


def test_dfs_default_outputs_negative_cycles_only(dev_snapshot: Path, tmp_path: Path):
    """Without --all, dfs writes exactly the negative subset of --all."""
    every = solver_cycles("dfs", dev_snapshot, 3, "0", "0", tmp_path / "all.json")
    result = run_solver("dfs", dev_snapshot, 3, "0", "0", ["--out", str(tmp_path / "neg.json")])
    assert result.returncode == 0, result.stderr
    with open(tmp_path / "neg.json", encoding="utf-8") as file:
        negative = json.load(file)
    assert len(negative) > 0
    assert negative == negative_only(every)


def test_all_is_dfs_only(dev_snapshot: Path):
    result = run_solver("bf", dev_snapshot, 3, "1", "1", ["--all"])
    assert result.returncode != 0
    assert "--all" in result.stderr


def test_count_only_with_out_is_an_error(dev_snapshot: Path, tmp_path: Path):
    result = run_solver("dfs", dev_snapshot, 3, "1", "1", ["--count-only", "--out", str(tmp_path / "x.json")])
    assert result.returncode != 0
    assert "--count-only" in result.stderr


@pytest.mark.parametrize("k", REAL_KS)
def test_pruned_visits_no_more_nodes(k: int, dev_snapshot: Path):
    """Pruning only removes subtrees: the pruned DFS finds the same negative
    cycles while visiting at most as many nodes as the plain DFS, and the
    plain DFS never reports a cut."""
    plain = parse_counts(run_solver("dfs", dev_snapshot, k, "0", "0", ["--count-only"]).stdout)
    pruned = parse_counts(run_solver("pruned", dev_snapshot, k, "0", "0", ["--count-only"]).stdout)
    assert pruned["negative cycles"] == plain["negative cycles"]
    assert int(pruned["nodes visited"]) <= int(plain["nodes visited"])
    assert int(plain["branches cut"]) == 0


@pytest.mark.parametrize("k, expected", [(2, "dfs"), (3, "dfs"), (4, "pruned"), (5, "pruned")])
def test_auto_reports_its_choice(k: int, expected: str, dev_snapshot: Path):
    """auto must say which DFS it ran and why, following the k rule."""
    result = run_solver("auto", dev_snapshot, k, "0", "0", ["--count-only"])
    assert result.returncode == 0, result.stderr
    counts = parse_counts(result.stdout)
    assert counts["solver"] == expected
    assert counts["auto chose"].startswith(expected + " (k = ")
