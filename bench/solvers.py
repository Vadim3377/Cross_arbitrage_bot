"""Running the C++ solver on a snapshot and reading its output.

Every measurement is enumeration only (--count-only): cycles are counted,
never stored, sorted or written. The solver does one untimed warm-up run,
then the timed runs, and prints each timed run's milliseconds
(enumeration_runs_ms); statistics are taken here from that list.
"""

import math
import statistics
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "solver" / "build"

# The benchmark graphs are already the pools we want, so no solver filter.
NO_FILTER = ["--min-weth", "0", "--min-depth", "0"]


def find_solver() -> Path:
    for name in ("solver", "solver.exe"):
        candidate = BUILD_DIR / name
        if candidate.is_file():
            return candidate
    raise RuntimeError("solver not built: run `make build` (or the cmake commands in README)")


def parse_output(stdout: str) -> dict[str, str]:
    """'name: value' lines into a dict (first colon splits)."""
    fields = {}
    for line in stdout.splitlines():
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        fields[name.strip()] = value.strip()
    return fields


def field_starting(fields: dict[str, str], prefix: str) -> str | None:
    """The value of the line whose name starts with prefix, e.g. the
    'enumeration_ms (median of 5)' line for prefix 'enumeration_ms ('."""
    for name, value in fields.items():
        if name.startswith(prefix):
            return value
    return None


def optional_int(fields: dict[str, str], name: str) -> int | None:
    if name in fields:
        return int(fields[name])
    return None


def percentile_nearest_rank(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile: the smallest value with at least fraction of
    the values at or below it. With fewer than 100 runs p99 is the maximum."""
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def summarise_runs(run_ms: list[float]) -> dict:
    return {
        "runs": len(run_ms),
        "median_ms": statistics.median(run_ms),
        "p99_ms": percentile_nearest_rank(run_ms, 0.99),
        "min_ms": min(run_ms),
        "max_ms": max(run_ms),
    }


def run_solver(solver: Path, command: str, snapshot: Path, start: str, k: int,
               runs: int, budget_ms: float, timeout_s: float,
               filter_args: list[str] | None = None) -> dict:
    """One solver invocation; returns counts and timing statistics.

    filter_args are --min-weth/--min-depth flags; default NO_FILTER.
    status is "ok", "timeout" (the whole invocation, warm-up included, took
    longer than timeout_s) or "error" (non-zero exit; stderr kept).
    """
    args = [str(solver), command, "--snapshot", str(snapshot), "--start", start,
            "--k", str(k), "--count-only", "--runs", str(runs), "--budget-ms", str(budget_ms)]
    if filter_args is None:
        args.extend(NO_FILTER)
    else:
        args.extend(filter_args)
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "timeout_s": timeout_s}
    if completed.returncode != 0:
        return {"status": "error", "stderr": completed.stderr.strip()}
    return result_from_output(parse_output(completed.stdout))


def result_from_output(fields: dict[str, str]) -> dict:
    run_ms = []
    for value in fields["enumeration_runs_ms"].split():
        run_ms.append(float(value))
    result = {"status": "ok", "solver_run": fields["solver"]}
    result.update(summarise_runs(run_ms))
    result["pools"] = int(fields["pools"])
    result["edges"] = int(fields["edges"])
    result["cycles_found"] = int(fields["cycles"])
    result["negative_cycles"] = int(fields["negative cycles"])
    result["nodes_visited"] = optional_int(fields, "nodes visited")
    result["branches_cut"] = optional_int(fields, "branches cut")
    best_back = field_starting(fields, "of which best_back_ms")
    if best_back is not None:
        result["best_back_median_ms"] = float(best_back)
    if "auto chose" in fields:
        result["auto_chose"] = fields["auto chose"]
    return result
