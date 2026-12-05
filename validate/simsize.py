"""Simulation-based sizing: python -m validate.simsize --block 26558577|26564177

Needs LOGS_RPC_URL (Infura, an archive endpoint: both blocks are historical).

The model sizes a loop with virtual reserves (sizing/compose.py), which is
exact for V2-style hops and for V3 hops that stay inside their tick range.
Here the input is chosen by simulation instead: the objective is the
simulated net profit, so tick crossings, real token transfers and the gas
actually used are all included, exactly, by construction.

Candidates: the depth >= 1 funnel (sizing/funnel.py, k <= 5, staleness filter
30 days, gas = data/gas_simulated_<block>.json) at the block; a cycle is a
candidate if it is profitable after gas in the model, or flagged
exceeds_range (its model x* crosses a tick, so the model's size and profit
do not hold). Ordered by model net profit, the first MAX_CANDIDATES (50)
are sized.

Search, per candidate: golden-section search for the maximum of
    net(x) = final WETH - x - transaction gas(x) x gas price
on [0, 2 * model x*], over integer wei. Profit is concave in the input
(a composition of concave increasing swap functions minus x), except for
small steps in gas when a tick is crossed. A simulation that reverts counts
as -infinity; when both probes revert, the upper part of the bracket is
dropped. The search stops when the bracket is narrower than
REL_TOL (1e-4) x the best input found, or after MAX_SIMULATIONS (30)
simulations, the first of which is the model x* itself. The result is the
best input simulated.

Gas price = baseFeePerGas of the block + the priority fee (both from the gas
file), as in validate/run.py.

Writes data/simsize_<block>.json.
"""

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import snapshot_file
from fetcher.redact import install_log_redaction, mask_url, register_url
from simulate import run as sim
from sizing import funnel

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SNAPSHOTS = {26558577: DATA / "snapshot_26558577.json", 26564177: DATA / "snapshot_26564177.json.gz"}
MIN_DEPTH = "1"
MAX_STALE_DAYS = "30"
MAX_CANDIDATES = 50
MAX_SIMULATIONS = 30
REL_TOL = 1e-4
INV_PHI = (math.sqrt(5) - 1) / 2
# One WETH slot check (2) + MAX_CANDIDATES x MAX_SIMULATIONS.
MAX_REQUESTS = 2 + MAX_CANDIDATES * MAX_SIMULATIONS


def candidates(snapshot_path: Path, snapshot: dict, gas_info: dict) -> tuple[list[dict], dict]:
    cycles = funnel.solver_cycles(snapshot_path, MIN_DEPTH, MAX_STALE_DAYS)
    result = funnel.run_funnel(snapshot, cycles, gas_info, 100, exact=True)
    chosen = []
    after_gas = 0
    exceeds = 0
    for record in result["records"]:
        is_after_gas = record["net_wei"] > 0
        is_exceeds = "exceeds_range" in record["flags"]
        after_gas += is_after_gas
        exceeds += is_exceeds
        if is_after_gas or is_exceeds:
            record["candidate_because"] = [name for name, flag in (("model_after_gas", is_after_gas),
                                                                   ("exceeds_range", is_exceeds)) if flag]
            chosen.append(record)
    chosen.sort(key=lambda record: -record["net_wei"])
    counts = {name: stage["cycles"] for name, stage in result["counts"].items()}
    counts.update({"candidates": len(chosen), "candidates_model_after_gas": after_gas,
                   "candidates_exceeds_range": exceeds, "sized": min(len(chosen), MAX_CANDIDATES)})
    return chosen[:MAX_CANDIDATES], counts


class Objective:
    """net(x) by simulation, cached per input."""

    def __init__(self, rpc, block: int, hops: list[tuple], gas_price: int) -> None:
        self.rpc = rpc
        self.block = block
        self.hops = hops
        self.gas_price = gas_price
        self.points: dict[int, dict] = {}

    def __call__(self, amount_in: int) -> float:
        if amount_in not in self.points:
            point = {"amount_in_wei": amount_in}
            if amount_in <= 0:
                point.update({"ok": False, "revert_text": "zero input (not simulated)"})
            else:
                result = sim.simulate(self.rpc, self.block, self.hops, amount_in)
                point["ok"] = result["ok"]
                if result["ok"]:
                    point.update({"final_balance_wei": result["final_balance"],
                                  "transaction_gas": result["transaction_gas"],
                                  "net_wei": result["final_balance"] - amount_in
                                  - result["transaction_gas"] * self.gas_price})
                else:
                    point["revert_text"] = result["revert_text"]
            self.points[amount_in] = point
        point = self.points[amount_in]
        if not point["ok"]:
            return -math.inf
        return point["net_wei"]

    def simulations(self) -> int:
        return sum(1 for amount, _ in self.points.items() if amount > 0)

    def best(self) -> dict | None:
        best = None
        for point in self.points.values():
            if point["ok"] and (best is None or point["net_wei"] > best["net_wei"]):
                best = point
        return best


def golden_section(objective: Objective, x_star: int) -> dict:
    """Golden-section search on [0, 2 x*]; one new simulation per step
    (the other probe is reused)."""
    objective(x_star)
    low, high = 0, 2 * x_star
    c = high - round(INV_PHI * (high - low))
    d = low + round(INV_PHI * (high - low))
    fc = objective(c)
    fd = objective(d)
    converged = False
    while True:
        best = objective.best()
        scale = x_star
        if best is not None:
            scale = best["amount_in_wei"]
        if high - low <= REL_TOL * scale or d <= c:
            converged = True
            break
        if objective.simulations() >= MAX_SIMULATIONS:
            break
        if fc >= fd:          # includes both -inf: drop the upper part
            high = d
            d, fd = c, fc
            c = high - round(INV_PHI * (high - low))
            fc = objective(c)
        else:
            low = c
            c, fc = d, fd
            d = low + round(INV_PHI * (high - low))
            fd = objective(d)
    return {"bracket_wei": [low, high], "converged": converged}


def size_one(rpc, block: int, snapshot: dict, record: dict, gas_price: int) -> dict:
    hops = sim.hops_for(snapshot, record)
    objective = Objective(rpc, block, hops, gas_price)
    x_star = record["x_star_wei"]
    search = golden_section(objective, x_star)
    at_x_star = objective.points[x_star]
    best = objective.best()
    described = funnel.describe(snapshot, record)
    row = {
        "path": described["path"], "pools": record["pools"], "dirs": record["dirs"],
        "pool_addresses": [hop["pool"] for hop in described["hops"]],
        "flags": record["flags"], "candidate_because": record["candidate_because"],
        "model": {"x_star_wei": x_star, "gross_wei": record["gross_wei"], "gas_units": record["gas_units"],
                  "net_wei": record["net_wei"]},
        "simulated_at_model_x_star": at_x_star,
        "simulated_optimum": best,
        "simulations": objective.simulations(),
        "search": search,
        "profitable_sized_by_simulation": best is not None and best["net_wei"] > 0,
        "points": sorted(objective.points.values(), key=lambda point: point["amount_in_wei"]),
    }
    return row


def summarise(rows: list[dict]) -> dict:
    def tally(selected: list[dict]) -> dict:
        profitable = sum(1 for row in selected if row["profitable_sized_by_simulation"])
        return {"sized": len(selected), "profitable": profitable, "unprofitable": len(selected) - profitable}

    exceeds = [row for row in rows if "exceeds_range" in row["flags"]]
    model_valid = [row for row in rows if funnel.model_valid(row)]
    after_gas = [row for row in rows if "model_after_gas" in row["candidate_because"]]
    improved = 0
    for row in rows:
        at_x = row["simulated_at_model_x_star"]
        if row["simulated_optimum"] is not None and (not at_x["ok"] or row["simulated_optimum"]["net_wei"] > at_x["net_wei"]):
            improved += 1
    return {"all": tally(rows), "exceeds_range": tally(exceeds), "model_valid": tally(model_valid),
            "model_after_gas": tally(after_gas), "converged": sum(1 for row in rows if row["search"]["converged"]),
            "optimum_better_than_model_x_star": improved,
            "simulations": sum(row["simulations"] for row in rows)}


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Size candidate loops by simulation (golden-section search).")
    parser.add_argument("--block", type=int, choices=sorted(SNAPSHOTS), required=True)
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    args = parser.parse_args(argv)
    install_log_redaction()
    load_dotenv(ROOT / ".env")
    url = os.environ["LOGS_RPC_URL"]
    register_url(url)
    rpc = sim.CountingRpc(Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60})), args.max_requests)
    started = time.perf_counter()
    snapshot_path = SNAPSHOTS[args.block]
    snapshot = snapshot_file.load(snapshot_path)
    gas_file = DATA / f"gas_simulated_{args.block}.json"
    gas_info = json.loads(gas_file.read_text(encoding="utf-8"))
    gas_price = int(gas_info["base_fee_per_gas"] + gas_info["priority_fee_per_gas"])
    chosen, counts = candidates(snapshot_path, snapshot, gas_info)
    print(f"block {args.block}: {json.dumps(counts)}", flush=True)
    from validate.run import deepest_weth_v2_pool
    sim.check_weth_slot(rpc, args.block, deepest_weth_v2_pool(snapshot))
    rows = []
    for record in chosen:
        row = size_one(rpc, args.block, snapshot, record, gas_price)
        rows.append(row)
        best = row["simulated_optimum"]
        best_text = "all reverted" if best is None else f"{best['net_wei'] / 1e18:+.6f} WETH at {best['amount_in_wei'] / 1e18:.6f}"
        print(f"{len(rows):2d} {row['path']} model {record['net_wei'] / 1e18:+.6f} at {record['x_star_wei'] / 1e18:.6f}"
              f" -> sim {best_text} ({row['simulations']} sims); requests {rpc.requests}", flush=True)
    summary = summarise(rows)
    counts["profitable_after_gas_sized_by_simulation"] = summary["all"]["profitable"]
    report = {
        "block": args.block, "snapshot": snapshot_path.name, "gas_file": gas_file.name, "endpoint": mask_url(url),
        "min_depth_weth": MIN_DEPTH, "max_stale_days": MAX_STALE_DAYS, "max_candidates": MAX_CANDIDATES,
        "max_simulations": MAX_SIMULATIONS, "rel_tol": REL_TOL, "gas_price_wei": gas_price,
        "funnel": counts, "summary": summary,
        "rpc_requests": rpc.requests, "rpc_requests_by_method": rpc.by_method,
        "seconds": round(time.perf_counter() - started, 1), "candidates": rows,
    }
    out = DATA / f"simsize_{args.block}.json"
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"funnel": counts, "summary": summary, "rpc_requests": rpc.requests,
                      "by_method": rpc.by_method, "seconds": report["seconds"]}, indent=1))
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
