"""Reproduce every benchmark: python -m bench.run

  python -m bench.run                  solvers, synthetic graphs, state refresh, charts
  python -m bench.run --skip-refresh   no RPC needed (refresh results kept if present)
  python -m bench.run --refresh-only   state refresh only (solver results kept)
  python -m bench.run --charts-only    redraw charts from bench/results.json
  python -m bench.run --path-finding-only   README Path finding table and crossover only
  python -m bench.run --quick          a few minutes: real pools up to 5,000, one random
                                       seed, k = 4, no synthetic graphs, no Path finding;
                                       writes bench/quick/ (not committed), never
                                       bench/results.json. Combines with the flags above.

What is measured (README, Optimisations & benchmarks):

  Path finding. bench/pathfinding.py: plain vs pruned DFS on the full
  snapshot under four filters (README Path finding), run first.

  Conditions. Power source, energy saver, power plan and power mode are
  recorded at the start and end of the run (bench/machine.py); timings on
  battery or with energy saver on are not comparable with plugged-in ones.

  Graphs. For each pool count N in plan.real_counts, from the committed snapshot:
    - the N deepest pools (bench/subsets.py, "prefix"), and
    - one random N-subset per seed in plan.random_seeds, drawn from the 2N deepest ("random"), the
      robustness check; skipped at N = all, where only one subset exists.
  Then synthetic graphs of plan.synthetic_counts pools, one per seed in
  plan.synthetic_seeds (bench/synthetic.py).

  Solvers. Each of SOLVERS at each k in plan.ks, enumeration only (--count-only),
  at least MIN_RUNS timed runs after an untimed warm-up, more while the
  timed total stays under RUN_BUDGET_MS (solver --budget-ms). bf does not
  use k, so it is run once per graph and reported under every k.

  Stopping. A (solver, k) pair is not run at larger N once its median at
  some N exceeded the last budget (12 s, one block): the point of the
  benchmark is where each solver crosses the budgets, and past 12 s each
  further run takes minutes.

  State refresh. bench/refresh.py, REFRESH_RUNS runs per real N; needs
  RPC_URL. Results go to bench/results.json, charts to bench/*.svg.

  The pool counts, seeds and k values come from a Plan: FULL_PLAN for the
  published numbers, QUICK_PLAN for --quick.
"""

import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bench import charts, machine, pathfinding, refresh, solvers, subsets, synthetic

ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = ROOT / "bench"
WORK_DIR = BENCH_DIR / "work"
SNAPSHOT_PATH = ROOT / "data" / "snapshot_26558577.json"
START = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"  # mainnet WETH

SOLVERS = ["dfs", "pruned", "auto", "bf", "dp"]
K_FREE_SOLVERS = ["bf"]
MIN_RUNS = 5
RUN_BUDGET_MS = 1000.0
BUDGETS_MS = [100.0, 12000.0]
SOLVER_TIMEOUT_S = 3600.0
REFRESH_RUNS = 3


@dataclass(frozen=True)
class Plan:
    """What one benchmark run measures, and where it writes."""
    name: str
    real_counts: list[int]
    include_all_pools: bool        # also N = every pool of the snapshot
    random_seeds: list[int]
    synthetic_counts: list[int]
    synthetic_seeds: list[int]
    ks: list[int]
    path_finding: bool             # rerun the README Path finding table
    out_dir: Path                  # results.json and charts go here

    @property
    def results_path(self) -> Path:
        return self.out_dir / "results.json"


FULL_PLAN = Plan(
    name="full",
    real_counts=[25, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000],
    include_all_pools=True,
    random_seeds=[1, 2, 3, 4, 5],
    synthetic_counts=[50000, 100000],
    synthetic_seeds=[1, 2, 3, 4, 5],
    ks=[3, 4, 5],
    path_finding=True,
    out_dir=BENCH_DIR,
)

# The main trend in a few minutes: the same subsets and solvers as the full
# run, cut to the sizes and the one k that run in seconds.
QUICK_PLAN = Plan(
    name="quick",
    real_counts=[25, 50, 100, 200, 500, 1000, 2000, 5000],
    include_all_pools=False,
    random_seeds=[1],
    synthetic_counts=[],
    synthetic_seeds=[],
    ks=[4],
    path_finding=False,
    out_dir=BENCH_DIR / "quick",
)


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)


# --- Graphs -------------------------------------------------------------------

def real_graphs(plan: Plan, snapshot: dict, ranked: list[dict], n: int) -> list[dict]:
    """The prefix subset of size n and, unless n is every pool, its random
    subsets. Each entry: {kind, seed, path} with the file written."""
    graphs = []
    pools = subsets.prefix_subset(ranked, n)
    path = WORK_DIR / f"prefix_{n}.json"
    subsets.write_subset(path, snapshot, subsets.tokens_used(snapshot, pools, START), pools)
    graphs.append({"kind": "prefix", "seed": None, "path": path})
    if n >= len(ranked):
        return graphs
    for seed in plan.random_seeds:
        pools = subsets.random_subset(ranked, n, seed)
        path = WORK_DIR / f"random_{n}_{seed}.json"
        subsets.write_subset(path, snapshot, subsets.tokens_used(snapshot, pools, START), pools)
        graphs.append({"kind": "random", "seed": seed, "path": path})
    return graphs


def synthetic_graphs(plan: Plan, snapshot: dict, n: int, descriptions: list[dict]) -> list[dict]:
    """One synthetic graph per seed; appends each one's distribution summary."""
    graphs = []
    for seed in plan.synthetic_seeds:
        generated = synthetic.generate(snapshot, n, seed, START)
        description = synthetic.describe(generated, START)
        description["seed"] = seed
        descriptions.append(description)
        path = WORK_DIR / f"synthetic_{n}_{seed}.json"
        subsets.write_subset(path, generated, generated["tokens"], generated["pools"])
        graphs.append({"kind": "synthetic", "seed": seed, "path": path})
    return graphs


# --- Solver runs --------------------------------------------------------------

def measure_graph(plan: Plan, solver: Path, graph: dict, n: int, stopped: dict,
                  records: list[dict]) -> None:
    """Every (solver, k) not yet stopped, on one graph."""
    k_free_results: dict[str, dict] = {}
    for k in plan.ks:
        for name in SOLVERS:
            if (name, k) in stopped:
                continue
            record = {"n": n, "kind": graph["kind"], "seed": graph["seed"], "k": k, "solver": name}
            if name in K_FREE_SOLVERS and name in k_free_results:
                record.update(k_free_results[name])
                record["measured_at_k"] = plan.ks[0]
                records.append(record)
                continue
            result = solvers.run_solver(solver, name, graph["path"], START, k,
                                        MIN_RUNS, RUN_BUDGET_MS, SOLVER_TIMEOUT_S)
            if name in K_FREE_SOLVERS:
                k_free_results[name] = result
            record.update(result)
            records.append(record)
            log(f"  N={n} {graph['kind']} seed={graph['seed']} k={k} {name}: {describe_result(result)}")


def describe_result(result: dict) -> str:
    if result["status"] != "ok":
        return result["status"]
    return (f"median {result['median_ms']:.3f} ms, p99 {result['p99_ms']:.3f} ms, "
            f"{result['runs']} runs, {result['negative_cycles']} negative")


def primary_records(records: list[dict], n: int, k: int, name: str) -> list[dict]:
    """The records that define the headline value at n: the prefix run for
    real N, every seed for synthetic N."""
    chosen = []
    for record in records:
        if record["n"] != n or record["k"] != k or record["solver"] != name:
            continue
        if record["kind"] in ("prefix", "synthetic"):
            chosen.append(record)
    return chosen


def update_stopped(plan: Plan, records: list[dict], n: int, stopped: dict) -> None:
    """Stop (solver, k) once its headline median at n is over the last budget
    or it did not finish."""
    for k in plan.ks:
        for name in SOLVERS:
            if (name, k) in stopped:
                continue
            chosen = primary_records(records, n, k, name)
            if not chosen:
                continue
            value = headline_median(chosen)
            if value is None or value > BUDGETS_MS[-1]:
                stopped[(name, k)] = n


def headline_median(chosen: list[dict]) -> float | None:
    """Median over the chosen records' medians; None if any did not finish."""
    medians = []
    for record in chosen:
        if record["status"] != "ok":
            return None
        medians.append(record["median_ms"])
    return statistics.median(medians)


def real_counts(plan: Plan, ranked: list[dict]) -> list[int]:
    counts = list(plan.real_counts)
    if plan.include_all_pools:
        counts.append(len(ranked))
    return counts


def run_solver_benchmarks(plan: Plan, results: dict) -> None:
    solver = solvers.find_solver()
    snapshot = subsets.load_snapshot(SNAPSHOT_PATH)
    ranked = subsets.pools_by_depth(snapshot)
    counts = real_counts(plan, ranked)
    records: list[dict] = []
    descriptions: list[dict] = []
    stopped: dict = {}
    results["solver_runs"] = records
    results["synthetic"] = {
        "method": "token cloning, bench/synthetic.py",
        "real": synthetic.describe(snapshot, START),
        "graphs": descriptions,
    }
    for n in counts + plan.synthetic_counts:
        log(f"N = {n}")
        if n in plan.synthetic_counts:
            graphs = synthetic_graphs(plan, snapshot, n, descriptions)
        else:
            graphs = real_graphs(plan, snapshot, ranked, n)
        for graph in graphs:
            measure_graph(plan, solver, graph, n, stopped, records)
        update_stopped(plan, records, n, stopped)
        write_results(plan, results)
    results["stopped_after"] = stopped_table(stopped)


def stopped_table(stopped: dict) -> list[dict]:
    table = []
    for (name, k), n in sorted(stopped.items()):
        table.append({"solver": name, "k": k, "last_n_run": n})
    return table


# --- Summary ------------------------------------------------------------------

def robustness_records(records: list[dict], n: int, k: int, name: str) -> list[dict]:
    """Records whose spread is reported: random subsets (real N) or seeds
    (synthetic N)."""
    chosen = []
    for record in records:
        if record["n"] == n and record["k"] == k and record["solver"] == name:
            if record["kind"] in ("random", "synthetic") and record["status"] == "ok":
                chosen.append(record)
    return chosen


def median_field(chosen: list[dict], field: str):
    values = []
    for record in chosen:
        if record.get(field) is not None:
            values.append(record[field])
    if not values:
        return None
    return statistics.median(values)


def summary_point(records: list[dict], n: int, k: int, name: str) -> dict | None:
    chosen = primary_records(records, n, k, name)
    if not chosen:
        return None
    point = {"n": n, "synthetic": chosen[0]["kind"] == "synthetic"}
    if headline_median(chosen) is None:
        point["status"] = "did not finish"
        return point
    point["status"] = "ok"
    point["median_ms"] = headline_median(chosen)
    point["p99_ms"] = median_field(chosen, "p99_ms")
    point["negative_cycles"] = median_field(chosen, "negative_cycles")
    point["nodes_visited"] = median_field(chosen, "nodes_visited")
    point["pools"] = median_field(chosen, "pools")
    spread = robustness_records(records, n, k, name)
    if spread:
        medians = []
        for record in spread:
            medians.append(record["median_ms"])
        point["spread_count"] = len(medians)
        point["spread_median_ms"] = statistics.median(medians)
        point["spread_min_ms"] = min(medians)
        point["spread_max_ms"] = max(medians)
    return point


def summarise(plan: Plan, records: list[dict]) -> dict:
    counts = []
    for record in records:
        if record["n"] not in counts:
            counts.append(record["n"])
    counts.sort()
    summary = {}
    for k in plan.ks:
        summary[str(k)] = {}
        for name in SOLVERS:
            points = []
            for n in counts:
                point = summary_point(records, n, k, name)
                if point is not None:
                    points.append(point)
            summary[str(k)][name] = points
    return summary


def crossing(points: list[dict], budget_ms: float) -> dict:
    """First N whose headline median is over budget, and the N before it."""
    last_under = None
    for point in points:
        if point["status"] != "ok" or point["median_ms"] > budget_ms:
            result = {"first_n_over": point["n"], "last_n_under": last_under}
            if point["status"] == "ok":
                result["median_ms_at_first_over"] = point["median_ms"]
            return result
        last_under = point["n"]
    return {"first_n_over": None, "last_n_under": last_under}


def degradation(summary: dict) -> dict:
    table = {}
    for k, by_solver in summary.items():
        table[k] = {}
        for name, points in by_solver.items():
            table[k][name] = {}
            for budget in BUDGETS_MS:
                table[k][name][f"{budget:g} ms"] = crossing(points, budget)
    return table


# --- State refresh ------------------------------------------------------------

def run_refresh_benchmarks(plan: Plan, results: dict) -> None:
    url = refresh.rpc_url_from_env()
    if not url:
        log("RPC_URL not set: state refresh skipped")
        return
    w3 = refresh.connect(url)
    snapshot = subsets.load_snapshot(SNAPSHOT_PATH)
    ranked = subsets.pools_by_depth(snapshot)
    section = {"endpoint": refresh.endpoint_label(url), "runs": [], "summary": []}
    results["state_refresh"] = section
    for n in real_counts(plan, ranked):
        pools = subsets.prefix_subset(ranked, n)
        seconds = []
        for run in range(REFRESH_RUNS):
            measured = refresh.refresh_once(w3, pools)
            measured["n"] = n
            measured["run"] = run + 1
            section["runs"].append(measured)
            seconds.append(measured["seconds"])
            log(f"refresh N={n} run {run + 1}: {measured['seconds']:.3f} s, "
                f"{measured['rpc_requests']} requests, {measured['pools_failed']} failed")
        section["summary"].append({"n": n, "median_s": statistics.median(seconds),
                                   "min_s": min(seconds), "max_s": max(seconds)})
        write_results(plan, results)


# --- Charts -------------------------------------------------------------------

def chart_series(by_solver: dict) -> list[dict]:
    series = []
    for name in SOLVERS:
        points = []
        for point in by_solver[name]:
            if point["status"] != "ok":
                continue
            chart_point = {"x": point["n"], "y": point["median_ms"], "synthetic": point["synthetic"]}
            if "spread_min_ms" in point:
                chart_point["low"] = point["spread_min_ms"]
                chart_point["high"] = point["spread_max_ms"]
            points.append(chart_point)
        if points:
            series.append({"label": name, "points": points, "dashed": name == "auto"})
    return series


def draw_charts(plan: Plan, results: dict) -> None:
    budget_lines = [(BUDGETS_MS[0], "100 ms"), (BUDGETS_MS[1], "12 s (one block)")]
    note = (f"median enumeration time; bars: range over {len(plan.random_seeds)} random subsets / seeds; "
            "hollow: synthetic")
    if "summary" not in results:
        return
    for k, by_solver in results["summary"].items():
        charts.render(plan.out_dir / f"runtime_k{k}.svg", f"Solver runtime vs pools, k = {k}",
                      "pools (N)", "enumeration time", " ms", chart_series(by_solver),
                      budget_lines, note)
    if "state_refresh" in results:
        points = []
        for row in results["state_refresh"]["summary"]:
            points.append({"x": row["n"], "y": row["median_s"], "low": row["min_s"], "high": row["max_s"]})
        charts.render(plan.out_dir / "state_refresh.svg", "State refresh vs pools",
                      "pools (N)", "time", " s", [{"label": "refresh", "points": points}],
                      [(BUDGETS_MS[1] / 1000, "12 s (one block)")],
                      f"median of {REFRESH_RUNS}; bars: min-max; {results['state_refresh']['endpoint']}")


# --- Results file -------------------------------------------------------------

def settings(plan: Plan) -> dict:
    counts: list = list(plan.real_counts)
    if plan.include_all_pools:
        counts.append("all")
    return {
        "plan": plan.name,
        "snapshot": str(SNAPSHOT_PATH.relative_to(ROOT)).replace("\\", "/"),
        "start": START,
        "real_counts": counts,
        "synthetic_counts": plan.synthetic_counts,
        "random_seeds": plan.random_seeds,
        "synthetic_seeds": plan.synthetic_seeds,
        "ks": plan.ks,
        "solvers": SOLVERS,
        "k_free_solvers": K_FREE_SOLVERS,
        "ordering": "depth = min of the two 1% depths, deepest first; tie-break value_weth, then address",
        "random_subsets": "N pools drawn without replacement from the 2N deepest",
        "solver_filter": "--min-weth 0 --min-depth 0 (the subset is the graph)",
        "timing": ("--count-only; untimed warm-up, then at least min_runs timed runs, more while "
                   "the timed total is under run_budget_ms (solver caps at 1000 runs)"),
        "min_runs": MIN_RUNS,
        "run_budget_ms": RUN_BUDGET_MS,
        "median": "statistics.median of the timed runs",
        "p99": "nearest rank; with fewer than 100 runs this is the slowest run",
        "budgets_ms": BUDGETS_MS,
        "stop_rule": "a (solver, k) is not run at larger N after its median exceeded 12 s",
        "solver_timeout_s": SOLVER_TIMEOUT_S,
        "refresh_runs": REFRESH_RUNS,
    }


def write_results(plan: Plan, results: dict) -> None:
    if "solver_runs" in results:
        results["summary"] = summarise(plan, results["solver_runs"])
        results["degradation"] = degradation(results["summary"])
    plan.out_dir.mkdir(parents=True, exist_ok=True)
    plan.results_path.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


def load_results(plan: Plan) -> dict:
    if plan.results_path.is_file():
        return json.loads(plan.results_path.read_text(encoding="utf-8"))
    return {}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reproduce the solver and state-refresh benchmarks.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--skip-refresh", action="store_true", help="solvers only; keep old refresh results")
    group.add_argument("--refresh-only", action="store_true", help="state refresh only; keep solver results")
    group.add_argument("--charts-only", action="store_true", help="redraw charts from results.json")
    group.add_argument("--path-finding-only", action="store_true",
                       help="README Path finding table and crossover only")
    parser.add_argument("--quick", action="store_true",
                        help="a few minutes: real pools up to 5,000, one seed, k = 4; writes bench/quick/")
    return parser.parse_args(argv)


def record_power(results: dict, when: str) -> None:
    """Store the power conditions under machine.power_at_<when>, and warn
    when they would slow the CPU."""
    state = machine.power_state()
    results["machine"]["power_at_" + when] = state
    if state is None:
        return
    if state["power_source"] != "plugged in" or state["energy_saver"]:
        log(f"warning: {state}: timings are not comparable with plugged-in runs")


def run_path_finding(plan: Plan, results: dict) -> None:
    solver = solvers.find_solver()
    results["path_finding"] = pathfinding.run_all(solver, SNAPSHOT_PATH, START, log)
    write_results(plan, results)


def choose_plan(args: argparse.Namespace) -> Plan:
    if args.quick:
        return QUICK_PLAN
    return FULL_PLAN


def main(argv: list[str] | None = None) -> None:
    # Labels contain "≥" and "→"; a Windows console or redirected file
    # defaults to a code page that cannot print them.
    sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    plan = choose_plan(args)
    started = time.perf_counter()
    results = load_results(plan)
    measuring = not args.charts_only
    if measuring:
        results["generated_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        results["machine"] = machine.describe()
        results["settings"] = settings(plan)
        record_power(results, "start")
    if measuring and not args.refresh_only and plan.path_finding:
        run_path_finding(plan, results)
    if measuring and not args.refresh_only and not args.path_finding_only:
        run_solver_benchmarks(plan, results)
    if measuring and not args.skip_refresh and not args.path_finding_only:
        run_refresh_benchmarks(plan, results)
    if measuring:
        record_power(results, "end")
        results["wall_seconds"] = time.perf_counter() - started
    write_results(plan, results)
    draw_charts(plan, results)
    log(f"wrote {plan.results_path.relative_to(ROOT)} and charts in "
        f"{plan.out_dir.relative_to(ROOT)} ({time.perf_counter() - started:.0f} s)")


if __name__ == "__main__":
    main(sys.argv[1:])
