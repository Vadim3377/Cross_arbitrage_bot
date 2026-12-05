"""Fee sensitivity: the funnel with every pool's fee scaled to a percentage.

For each level in FEE_PERCENTS, every pool's fee becomes fee * level / 100
and the funnel is rerun: negative cycles, profitable at x*, after gas,
after gas with the model valid.

Two differences from the main funnel, both forced by the scaled fees:
  - cycles come from the Python oracle (oracle/brute.py), not the C++
    solver: the solver reads fee_bps as an integer, and 30 bps * 25% =
    7.5 bps is not one. The tests prove the two return identical cycles;
    run_level checks it again at 100%;
  - gross profit is the exact rational model for every cycle (no on-chain
    integer check): getAmountOut hard-codes the real 0.3% fee.
ASSUMPTIONS: depth filters use the depths stored in the snapshot, which
were computed with the real fees; gas is the same at every level; the
staleness filter is the same as in the main funnel.
"""

from oracle.brute import find_cycles
from sizing import funnel

FEE_PERCENTS = [100, 75, 50, 25, 0]


def scaled_snapshot(snapshot: dict, fee_percent: int) -> dict:
    """Shallow copy with fee_bps scaled (a float where not an integer)."""
    pools = []
    for pool in snapshot["pools"]:
        copy = dict(pool)
        copy["fee_bps"] = pool["fee_bps"] * fee_percent / 100
        pools.append(copy)
    scaled = dict(snapshot)
    scaled["pools"] = pools
    return scaled


def negative_oracle_cycles(snapshot: dict, fee_percent: int, min_depth_wei: int,
                           max_stale_days: int | None) -> list[dict]:
    """Negative cycles (sum_w < 0) at this fee level, as solver-style records."""
    found = find_cycles(scaled_snapshot(snapshot, fee_percent), funnel.START, funnel.MAX_HOPS, 0, min_depth_wei,
                        max_stale_days)
    records = []
    for cycle in found:
        if cycle.sum_w >= 0.0:
            continue
        tokens = []
        for token in cycle.tokens:
            tokens.append(snapshot["tokens"][token]["address"])
        records.append({"pools": cycle.pools, "dirs": cycle.directions, "tokens": tokens, "sum_w": cycle.sum_w})
    return records


def cycle_keys(cycles: list[dict]) -> set:
    keys = set()
    for cycle in cycles:
        keys.add((tuple(cycle["pools"]), tuple(cycle["dirs"])))
    return keys


def run_level(snapshot: dict, gas_info: dict, fee_percent: int, min_depth_wei: int,
              max_stale_days: int | None, solver_cycles: list[dict]) -> dict:
    cycles = negative_oracle_cycles(snapshot, fee_percent, min_depth_wei, max_stale_days)
    if fee_percent == 100 and cycle_keys(cycles) != cycle_keys(solver_cycles):
        raise RuntimeError("oracle and solver disagree on the negative cycles at real fees")
    result = funnel.run_funnel(snapshot, cycles, gas_info, fee_percent, exact=False)
    counts = {}
    for stage, stage_counts in result["counts"].items():
        counts[stage] = stage_counts["cycles"]
    return {"fee_percent": fee_percent, "counts": counts,
            "intermediate_tokens_after_gas": result["intermediate_tokens"]["profitable_after_gas"]}


def run_all(snapshot: dict, gas_info: dict, min_depth_wei: int, max_stale_days: int | None,
            solver_cycles: list[dict]) -> list[dict]:
    levels = []
    for fee_percent in FEE_PERCENTS:
        levels.append(run_level(snapshot, gas_info, fee_percent, min_depth_wei, max_stale_days, solver_cycles))
    return levels
