"""Validation: solve -> size -> simulate, and compare prediction with execution.

    python -m validate              D5b: the committed snapshot (block 26558577),
                                    simulated at that block through LOGS_RPC_URL
                                    (an archive endpoint; RPC_URL refuses old state).
    python -m validate --fresh      D5a: a new snapshot now (fetcher.discover --refresh,
                                    into validate/work/), then the same pipeline at
                                    its block through RPC_URL.

Simulated sets (simulate/run.py, one eth_call each):
  depth_1          every negative cycle at depth >= 1 WETH (k <= 5, staleness
                   filter on), at its x*;
  depth_0.1        every cycle that survives gas at depth >= 0.1 (filter on), at x*;
  stale_removed    the TOP_STALE best after-gas cycles at depth >= 0.1 that the
                   staleness filter removes (filter off), at x*;
  v2_control       every V2-only cycle with k <= 3 at depth >= 1, profitable or
                   not, at CONTROL_INPUT: the exact-integer prediction must
                   equal the simulated output to the wei.

Gas: per hop type, the median of the gas each successful hop used inside the
executor; overhead, the median of (transaction gas - sum of hop gas), where
transaction gas = 21,000 + calldata + the executor's measured gas (or the
EIP-7623 floor if higher). Written as data/gas_simulated_<block>.json in the
format sizing/gas.py reads, then the funnel is rerun with it.
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from fractions import Fraction
from math import floor
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from bench.solvers import find_solver
from fetcher import snapshot_file
from fetcher.redact import install_log_redaction, mask_url, register_url
from fetcher.v2math import get_amount_out
from simulate import run as sim
from sizing import funnel
from sizing.compose import hop_map

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WORK = ROOT / "validate" / "work"
COMMITTED_SNAPSHOT = DATA / "snapshot_26558577.json"
ESTIMATE_GAS = DATA / "gas_26558577.json"   # source of the priority-fee assumption
MAX_STALE_DAYS = "30"
TOP_STALE = 10
CONTROL_K = 3
CONTROL_INPUT = 10 ** 17                    # 0.1 WETH
WEI_PER_WETH = 10 ** 18


def connect(variable: str) -> Web3:
    url = os.environ[variable]
    register_url(url)
    return Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60}))


def all_cycles(snapshot_path: Path, min_depth: str, k: int) -> list[dict]:
    """Every cycle (not only negative ones) from the solver, filter on."""
    out = WORK / "all_cycles.json"
    WORK.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(find_solver()), "dfs", "--snapshot", str(snapshot_path), "--start", funnel.START,
                    "--k", str(k), "--min-weth", "0", "--min-depth", min_depth, "--max-stale-days", MAX_STALE_DAYS,
                    "--all", "--runs", "1", "--out", str(out)], check=True, capture_output=True, text=True)
    return json.loads(out.read_text(encoding="utf-8"))


def all_v2(snapshot: dict, cycle: dict) -> bool:
    for pool_index in cycle["pools"]:
        if snapshot["pools"][pool_index]["model"] != "v2":
            return False
    return True


def predicted_hops(snapshot: dict, cycle: dict, amount_in: int) -> tuple[list[int], str]:
    """Predicted output of every hop: exact integers if all hops are V2-style,
    otherwise the model (virtual reserves for V3), rounded down per hop."""
    hops = funnel.make_hops(snapshot, cycle, 100)
    outputs = []
    if all_v2(snapshot, cycle):
        amount = amount_in
        for hop in hops:
            amount = get_amount_out(amount, hop.reserve_in, hop.reserve_out)
            outputs.append(amount)
        return outputs, "v2_exact"
    amount = Fraction(amount_in)
    for hop in hops:
        single = hop_map(hop)
        amount = Fraction(single.a * amount, single.b + single.c * amount)
        outputs.append(floor(amount))
    return outputs, "model"


def symbols(snapshot: dict) -> dict[str, str]:
    result = {}
    for token in snapshot["tokens"]:
        result[token["address"]] = token["symbol"]
    return result


def describe_path(snapshot: dict, cycle: dict) -> str:
    names = symbols(snapshot)
    parts = []
    for token in cycle["tokens"]:
        parts.append(names[token])
    return " -> ".join(parts)


def simulate_one(rpc: sim.CountingRpc, block: int, snapshot: dict, cycle: dict, amount_in: int) -> dict:
    predicted, method = predicted_hops(snapshot, cycle, amount_in)
    result = sim.simulate(rpc, block, sim.hops_for(snapshot, cycle), amount_in)
    models = []
    for pool_index in cycle["pools"]:
        models.append(snapshot["pools"][pool_index]["model"])
    row = {"path": describe_path(snapshot, cycle), "pools": cycle["pools"], "dirs": cycle["dirs"],
           "models": models, "amount_in_wei": amount_in, "prediction": method,
           "predicted_out_wei": predicted[-1], "predicted_hop_out": predicted, "simulation": result}
    if result["ok"]:
        row["simulated_out_wei"] = result["final_balance"]
        row["difference_wei"] = result["final_balance"] - predicted[-1]
    return row


def simulate_set(rpc, block, snapshot, cycles_and_inputs: list[tuple[dict, int]]) -> list[dict]:
    rows = []
    for cycle, amount_in in cycles_and_inputs:
        rows.append(simulate_one(rpc, block, snapshot, cycle, amount_in))
    return rows


def records_to_inputs(records: list[dict]) -> list[tuple[dict, int]]:
    pairs = []
    for record in records:
        pairs.append((record, record["x_star_wei"]))
    return pairs


def measured_gas(rows: list[dict]) -> dict:
    """Median gas per hop type and median overhead, over successful simulations."""
    per_type: dict[str, list[int]] = {}
    overheads = []
    for row in rows:
        result = row["simulation"]
        if not result["ok"]:
            continue
        for model, gas_used in zip(row["models"], result["hop_gas"]):
            per_type.setdefault(model, []).append(gas_used)
        overheads.append(result["transaction_gas"] - sim.INTRINSIC_GAS - sum(result["hop_gas"]))
    per_hop = {}
    for model, values in per_type.items():
        per_hop[model] = {"samples": len(values), "gas_per_hop": statistics.median(values),
                          "min": min(values), "max": max(values)}
    return {"per_hop": per_hop, "overhead_gas": statistics.median(overheads), "overhead_samples": len(overheads)}


def gas_file(block: int, base_fee: int, priority_fee: float, gas: dict) -> dict:
    return {"block": block, "base_fee_per_gas": base_fee, "priority_fee_per_gas": priority_fee,
            "intrinsic_gas": sim.INTRINSIC_GAS, "overhead_gas": gas["overhead_gas"], "per_hop": gas["per_hop"],
            "overhead_samples": gas["overhead_samples"],
            "status": f"SIMULATED: medians over eth_call executions of simulate/CycleExecutor.sol at block {block}"}


def simulated_net(row: dict, gas_price: float) -> int | None:
    result = row["simulation"]
    if not result["ok"]:
        return None
    return result["final_balance"] - row["amount_in_wei"] - int(result["transaction_gas"] * gas_price)


def add_flags(snapshot: dict, rows: list[dict]) -> None:
    """The funnel's model flags for each simulated row (sizing/funnel.py):
    v3_approx, and exceeds_range / beyond_tick_data / no_tick_data where
    the virtual-reserve model is not valid at the simulated input."""
    for row in rows:
        hops = funnel.make_hops(snapshot, row, 100)
        row["flags"] = funnel.cycle_flags(funnel.v3_statuses(snapshot, hops, row["amount_in_wei"]))


def summarise_by_validity(rows: list[dict], gas_price: float) -> dict:
    """summarise() separately for rows whose model is valid and the rest."""
    valid = []
    invalid = []
    for row in rows:
        if funnel.model_valid(row):
            valid.append(row)
        else:
            invalid.append(row)
    return {"all": summarise(rows, gas_price), "model_valid": summarise(valid, gas_price),
            "model_not_valid": summarise(invalid, gas_price)}


def summarise(rows: list[dict], gas_price: float) -> dict:
    ok = 0
    exact = 0
    reverts: dict[str, int] = {}
    profitable = 0
    for row in rows:
        result = row["simulation"]
        if not result["ok"]:
            reverts[result["revert_text"]] = reverts.get(result["revert_text"], 0) + 1
            continue
        ok += 1
        if row["difference_wei"] == 0:
            exact += 1
        net = simulated_net(row, gas_price)
        row["simulated_net_wei"] = net
        if net > 0:
            profitable += 1
    return {"simulated": len(rows), "executed": ok, "exact_match": exact, "reverted": len(rows) - ok,
            "revert_reasons": reverts, "profitable_after_simulated_gas": profitable}


def funnel_counts(snapshot: dict, cycles: list[dict], gas_info: dict) -> dict:
    result = funnel.run_funnel(snapshot, cycles, gas_info, 100, exact=True)
    counts = {}
    for stage, stage_counts in result["counts"].items():
        counts[stage] = stage_counts["cycles"]
    return counts


def validate(snapshot_path: Path, w3: Web3, endpoint: str) -> dict:
    started = time.perf_counter()
    snapshot = snapshot_file.load(snapshot_path)
    block = snapshot["block"]
    rpc = sim.CountingRpc(w3)
    header = rpc.request("eth_getBlockByNumber", [hex(block), False])["result"]
    base_fee = int(header["baseFeePerGas"], 16)
    estimate = json.loads(ESTIMATE_GAS.read_text(encoding="utf-8"))
    priority_fee = estimate["priority_fee_per_gas"]
    sim.check_weth_slot(rpc, block, deepest_weth_v2_pool(snapshot))
    estimate_now = dict(estimate)
    estimate_now["base_fee_per_gas"] = base_fee

    depth_1 = funnel.solver_cycles(snapshot_path, "1", MAX_STALE_DAYS)
    depth_1_records = funnel.run_funnel(snapshot, depth_1, estimate_now, 100, exact=True)["records"]
    depth_01 = funnel.solver_cycles(snapshot_path, "0.1", MAX_STALE_DAYS)
    _, depth_01_after_gas, _ = funnel.stages(funnel.run_funnel(snapshot, depth_01, estimate_now, 100, exact=True)["records"])
    stale_removed = removed_by_filter(snapshot, snapshot_path, estimate_now, depth_01_after_gas)
    control = []
    for cycle in all_cycles(snapshot_path, "1", CONTROL_K):
        if all_v2(snapshot, cycle):
            control.append((cycle, CONTROL_INPUT))

    sets = {
        "depth_1": simulate_set(rpc, block, snapshot, records_to_inputs(depth_1_records)),
        "depth_0.1": simulate_set(rpc, block, snapshot, records_to_inputs(depth_01_after_gas)),
        "stale_removed": simulate_set(rpc, block, snapshot, records_to_inputs(stale_removed)),
        "v2_control": simulate_set(rpc, block, snapshot, control),
    }
    every_row = []
    for rows in sets.values():
        every_row.extend(rows)
    gas = measured_gas(every_row)
    simulated_gas = gas_file(block, base_fee, priority_fee, gas)
    gas_price = base_fee + priority_fee
    summaries = {}
    for name, rows in sets.items():
        add_flags(snapshot, rows)
        summaries[name] = summarise_by_validity(rows, gas_price)
    return {
        "block": block, "snapshot": snapshot_path.name, "endpoint": mask_url(endpoint),
        "rpc_requests": rpc.requests, "seconds": round(time.perf_counter() - started, 1),
        "max_stale_days": MAX_STALE_DAYS, "control_input_wei": CONTROL_INPUT,
        "gas_estimate": {"per_hop": estimate["per_hop"], "intrinsic_gas": estimate["intrinsic_gas"]},
        "gas_simulated": simulated_gas,
        "funnel_estimated_gas": {"depth_1": funnel_counts(snapshot, depth_1, estimate_now),
                                 "depth_0.1": funnel_counts(snapshot, depth_01, estimate_now)},
        "funnel_simulated_gas": {"depth_1": funnel_counts(snapshot, depth_1, simulated_gas),
                                 "depth_0.1": funnel_counts(snapshot, depth_01, simulated_gas)},
        "summaries": summaries, "sets": sets,
    }


def deepest_weth_v2_pool(snapshot: dict) -> str:
    """The V2 pool holding the most WETH: a known WETH holder for the slot check."""
    best = None
    best_reserve = -1
    for pool in snapshot["pools"]:
        if pool["model"] != "v2" or funnel.START not in (pool["token0"], pool["token1"]):
            continue
        reserve = int(pool["reserve1"])
        if pool["token0"] == funnel.START:
            reserve = int(pool["reserve0"])
        if reserve > best_reserve:
            best = pool["address"]
            best_reserve = reserve
    return best


def removed_by_filter(snapshot, snapshot_path, gas_info, kept_after_gas) -> list[dict]:
    """The TOP_STALE best (by net) after-gas cycles at depth >= 0.1 that only
    exist with the staleness filter off."""
    kept = set()
    for record in kept_after_gas:
        kept.add((tuple(record["pools"]), tuple(record["dirs"])))
    unfiltered = funnel.solver_cycles(snapshot_path, "0.1", "off")
    _, after_gas, _ = funnel.stages(funnel.run_funnel(snapshot, unfiltered, gas_info, 100, exact=True)["records"])
    removed = []
    for record in after_gas:
        if (tuple(record["pools"]), tuple(record["dirs"])) not in kept:
            removed.append(record)
    removed.sort(key=lambda record: record["net_wei"], reverse=True)
    return removed[:TOP_STALE]


def fresh_snapshot() -> Path:
    """A new snapshot of the tracked pools, into validate/work/."""
    WORK.mkdir(parents=True, exist_ok=True)
    out = WORK / "snapshot_fresh.json"
    subprocess.run([sys.executable, "-m", "fetcher.discover", "--refresh", "--out", str(out)], check=True,
                   cwd=ROOT, stdout=subprocess.DEVNULL)
    return out


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Solve, size and simulate; compare prediction with execution.")
    parser.add_argument("--fresh", action="store_true", help="new snapshot now (D5a) instead of block 26558577")
    args = parser.parse_args(argv)
    install_log_redaction()
    load_dotenv(ROOT / ".env")
    if args.fresh:
        started = time.perf_counter()
        snapshot_path = fresh_snapshot()
        fetch_seconds = round(time.perf_counter() - started, 1)
        variable = "RPC_URL"
    else:
        snapshot_path = COMMITTED_SNAPSHOT
        fetch_seconds = None
        variable = "LOGS_RPC_URL"
    report = validate(snapshot_path, connect(variable), os.environ[variable])
    report["fetch_seconds"] = fetch_seconds
    if args.fresh:
        meta = json.loads(snapshot_path.with_name(snapshot_path.stem + ".meta.json").read_text(encoding="utf-8"))
        report["fetch_rpc"] = meta["rpc"]
        report["fetch_last_update"] = meta["last_update"]
    name = f"validation_{report['block']}.json"
    if args.fresh:
        name = f"validation_fresh_{report['block']}.json"
    (DATA / name).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    if not args.fresh:
        gas_out = DATA / f"gas_simulated_{report['block']}.json"
        gas_out.write_text(json.dumps(report["gas_simulated"], indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"block": report["block"], "rpc_requests": report["rpc_requests"], "seconds": report["seconds"],
                      "fetch_seconds": fetch_seconds, "summaries": report["summaries"],
                      "gas_simulated": {key: report["gas_simulated"][key] for key in ("per_hop", "overhead_gas")},
                      "funnel_estimated_gas": report["funnel_estimated_gas"],
                      "funnel_simulated_gas": report["funnel_simulated_gas"]}, indent=1))
    print(f"wrote data/{name}")


if __name__ == "__main__":
    main(sys.argv[1:])
