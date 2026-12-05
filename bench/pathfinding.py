"""The README Path finding measurements: plain vs pruned DFS on the full
committed snapshot under four pool filters.

  table      k = 2..5 per filter: one solver invocation each (median of 5
             timed runs after a warm-up), negative cycles, nodes visited,
             best_back time. Both solvers must report the same negative
             cycles, or the run stops.
  crossover  k = 2, 3, 4 per filter: CROSSOVER_PAIRS paired invocations
             (plain, then pruned), the evidence behind `solver auto`'s rule.

Unlike the scaling benchmark (bench/run.py), these graphs keep every token
of the snapshot, as the solver does when run on the snapshot directly.
"""

import statistics
from pathlib import Path

from bench import solvers

# (label, --min-weth, --min-depth)
FILTERS = [
    ("depth ≥ 1 WETH", "0", "1"),
    ("depth ≥ 0.1 WETH", "0", "0.1"),
    ("value ≥ 1 WETH only", "1", "0"),
    ("no filter", "0", "0"),
]
TABLE_KS = [2, 3, 4, 5]
CROSSOVER_KS = [2, 3, 4]
CROSSOVER_PAIRS = 9
TABLE_RUNS = 5
TIMEOUT_S = 3600.0


def run_filtered(solver: Path, command: str, snapshot: Path, start: str, k: int,
                 min_weth: str, min_depth: str) -> dict:
    """One invocation with exactly TABLE_RUNS timed runs (no extra budget).

    The staleness filter is off: the published table was measured on every
    pool that passes the value and depth filters (README, Path finding)."""
    result = solvers.run_solver(solver, command, snapshot, start, k, TABLE_RUNS, 0.0, TIMEOUT_S,
                                ["--min-weth", min_weth, "--min-depth", min_depth, "--max-stale-days", "off"])
    if result["status"] != "ok":
        raise RuntimeError(f"{command} k={k} {min_weth}/{min_depth}: {result}")
    return result


def table_row(solver: Path, snapshot: Path, start: str, label: str, min_weth: str,
              min_depth: str, k: int) -> dict:
    plain = run_filtered(solver, "dfs", snapshot, start, k, min_weth, min_depth)
    pruned = run_filtered(solver, "pruned", snapshot, start, k, min_weth, min_depth)
    if plain["negative_cycles"] != pruned["negative_cycles"]:
        raise RuntimeError(f"plain and pruned disagree at {label}, k = {k}")
    return {
        "filter": label, "min_weth": min_weth, "min_depth": min_depth, "k": k,
        "pools": plain["pools"],
        "negative_cycles": plain["negative_cycles"],
        "plain_median_ms": plain["median_ms"],
        "pruned_median_ms": pruned["median_ms"],
        "best_back_median_ms": pruned["best_back_median_ms"],
        "speed_up": plain["median_ms"] / pruned["median_ms"],
        "plain_nodes": plain["nodes_visited"],
        "pruned_nodes": pruned["nodes_visited"],
        "branches_cut": pruned["branches_cut"],
    }


def crossover_row(solver: Path, snapshot: Path, start: str, label: str, min_weth: str,
                  min_depth: str, k: int) -> dict:
    """CROSSOVER_PAIRS paired invocations; each gives one median-of-5."""
    plain = []
    pruned = []
    pruned_wins = 0
    for _pair in range(CROSSOVER_PAIRS):
        a = run_filtered(solver, "dfs", snapshot, start, k, min_weth, min_depth)["median_ms"]
        b = run_filtered(solver, "pruned", snapshot, start, k, min_weth, min_depth)["median_ms"]
        plain.append(a)
        pruned.append(b)
        if b < a:
            pruned_wins += 1
    return {
        "filter": label, "k": k, "pairs": CROSSOVER_PAIRS,
        "plain_median_ms": statistics.median(plain),
        "pruned_median_ms": statistics.median(pruned),
        "ratio_plain_over_pruned": statistics.median(plain) / statistics.median(pruned),
        "pruned_faster_pairs": pruned_wins,
    }


def run_all(solver: Path, snapshot: Path, start: str, log) -> dict:
    table = []
    for label, min_weth, min_depth in FILTERS:
        for k in TABLE_KS:
            row = table_row(solver, snapshot, start, label, min_weth, min_depth, k)
            table.append(row)
            log(f"path finding {label} k={k}: plain {row['plain_median_ms']:.3f} ms, "
                f"pruned {row['pruned_median_ms']:.3f} ms")
    crossover = []
    for label, min_weth, min_depth in FILTERS:
        for k in CROSSOVER_KS:
            row = crossover_row(solver, snapshot, start, label, min_weth, min_depth, k)
            crossover.append(row)
            log(f"crossover {label} k={k}: pruned faster in {row['pruned_faster_pairs']}/{CROSSOVER_PAIRS}")
    return {
        "snapshot": str(snapshot.name),
        "timing": f"--count-only, median of {TABLE_RUNS} timed runs after a warm-up",
        "table": table,
        "crossover": crossover,
    }
