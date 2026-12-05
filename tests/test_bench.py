"""Benchmark helpers: subset selection, synthetic graphs, statistics, charts,
and the solver's --runs / --budget-ms flags the benchmark relies on."""

import subprocess
from pathlib import Path

import pytest

from bench import charts, run, solvers, subsets, synthetic

ROOT = Path(__file__).resolve().parent.parent
DEV_SNAPSHOT = ROOT / "data" / "dev" / "snapshot_dev.json"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"


def make_pool(address: str, depth0: str, depth1: str, value: str) -> dict:
    return {"address": address, "depth_1pct_weth": [depth0, depth1], "value_weth": value}


def test_pool_depth_is_the_shallower_direction():
    assert str(subsets.pool_depth(make_pool("0x1", "5", "2", "9"))) == "2"


def test_ranking_is_deepest_first_then_value_then_address():
    pools = [
        make_pool("0xb", "1", "1", "3"),
        make_pool("0xa", "1", "1", "3"),
        make_pool("0xc", "1", "1", "7"),
        make_pool("0xd", "4", "2", "1"),
    ]
    ranked = subsets.pools_by_depth({"pools": pools})
    assert [pool["address"] for pool in ranked] == ["0xd", "0xc", "0xa", "0xb"]


@pytest.fixture(scope="module")
def dev_snapshot() -> dict:
    return subsets.load_snapshot(DEV_SNAPSHOT)


def test_random_subset_is_seeded_and_drawn_from_the_2n_deepest(dev_snapshot):
    ranked = subsets.pools_by_depth(dev_snapshot)
    first = subsets.random_subset(ranked, 40, 3)
    again = subsets.random_subset(ranked, 40, 3)
    other = subsets.random_subset(ranked, 40, 4)
    allowed = set()
    for pool in ranked[:80]:
        allowed.add(pool["address"])
    assert first == again
    assert first != other
    assert len(first) == 40
    for pool in first:
        assert pool["address"] in allowed


def test_subset_file_holds_only_used_tokens_and_start(dev_snapshot, tmp_path):
    ranked = subsets.pools_by_depth(dev_snapshot)
    pools = subsets.prefix_subset(ranked, 10)
    tokens = subsets.tokens_used(dev_snapshot, pools, WETH)
    used = {WETH.lower()}
    for pool in pools:
        used.add(pool["token0"].lower())
        used.add(pool["token1"].lower())
    found = set()
    for token in tokens:
        found.add(token["address"].lower())
    assert found == used
    path = tmp_path / "subset.json"
    subsets.write_subset(path, dev_snapshot, tokens, pools)
    written = subsets.load_snapshot(path)
    assert len(written["pools"]) == 10
    assert set(written["pools"][0]) == set(subsets.SOLVER_POOL_FIELDS)


def test_synthetic_graph_has_exact_size_and_only_real_pool_parameters(dev_snapshot):
    target = len(dev_snapshot["pools"]) * 2 + 7
    generated = synthetic.generate(dev_snapshot, target, 1, WETH)
    real_parameters = set()
    for pool in dev_snapshot["pools"]:
        real_parameters.add((pool["reserve0"], pool["reserve1"], pool["fee_bps"]))
    assert len(generated["pools"]) == target
    for pool in generated["pools"]:
        assert (pool["reserve0"], pool["reserve1"], pool["fee_bps"]) in real_parameters
    addresses = set()
    for pool in generated["pools"]:
        addresses.add(pool["address"])
    assert len(addresses) == target


def test_synthetic_graph_never_clones_the_start_token(dev_snapshot):
    generated = synthetic.generate(dev_snapshot, len(dev_snapshot["pools"]) * 3, 2, WETH)
    weth_entries = 0
    for token in generated["tokens"]:
        if token["address"].lower() == WETH.lower():
            weth_entries += 1
    assert weth_entries == 1


def test_synthetic_generation_is_seeded(dev_snapshot):
    target = len(dev_snapshot["pools"]) * 2
    assert synthetic.generate(dev_snapshot, target, 5, WETH) == synthetic.generate(dev_snapshot, target, 5, WETH)


def test_nearest_rank_percentile():
    values = [5.0, 1.0, 4.0, 2.0, 3.0]
    assert solvers.percentile_nearest_rank(values, 0.99) == 5.0
    assert solvers.percentile_nearest_rank(values, 0.5) == 3.0
    hundred = []
    for i in range(1, 101):
        hundred.append(float(i))
    assert solvers.percentile_nearest_rank(hundred, 0.99) == 99.0


def test_crossing_finds_first_n_over_budget():
    points = [
        {"n": 10, "status": "ok", "median_ms": 5.0},
        {"n": 20, "status": "ok", "median_ms": 50.0},
        {"n": 40, "status": "ok", "median_ms": 500.0},
    ]
    assert run.crossing(points, 100.0) == {"first_n_over": 40, "last_n_under": 20,
                                           "median_ms_at_first_over": 500.0}
    assert run.crossing(points, 1000.0) == {"first_n_over": None, "last_n_under": 40}


def test_chart_is_written(tmp_path):
    path = tmp_path / "chart.svg"
    series = [{"label": "a", "points": [{"x": 10, "y": 0.5}, {"x": 1000, "y": 20.0, "low": 10.0, "high": 30.0}]}]
    charts.render(path, "t", "x", "y", " ms", series, [(100.0, "100 ms")], "note")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("<svg")
    assert "100 ms" in text


def built_solver() -> Path | None:
    try:
        return solvers.find_solver()
    except RuntimeError:
        return None


SOLVER = built_solver()
needs_solver = pytest.mark.skipif(SOLVER is None, reason="solver not built yet (run make build)")


@needs_solver
def test_runs_flag_sets_the_number_of_timed_runs():
    result = solvers.run_solver(SOLVER, "dfs", DEV_SNAPSHOT, WETH, 3, 7, 0.0, 60.0)
    assert result["status"] == "ok"
    assert result["runs"] == 7


@needs_solver
def test_budget_adds_runs_beyond_the_minimum():
    result = solvers.run_solver(SOLVER, "dp", DEV_SNAPSHOT, WETH, 3, 5, 20.0, 60.0)
    assert result["status"] == "ok"
    assert result["runs"] > 5


@needs_solver
def test_runs_out_of_range_is_refused():
    completed = subprocess.run([str(SOLVER), "dfs", "--snapshot", str(DEV_SNAPSHOT), "--runs", "0"],
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode != 0
    assert "--runs" in completed.stderr


def test_quick_plan_is_small_and_writes_elsewhere():
    quick = run.choose_plan(run.parse_args(["--quick"]))
    full = run.choose_plan(run.parse_args([]))
    assert quick is run.QUICK_PLAN
    assert full is run.FULL_PLAN
    assert quick.results_path != full.results_path
    assert max(quick.real_counts) == 5000
    assert not quick.include_all_pools
    assert quick.random_seeds == [1]
    assert quick.ks == [4]
    assert quick.synthetic_counts == []
    assert not quick.path_finding
