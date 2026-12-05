"""Findings: python -m sizing.run [--snapshot F] [--measure-gas] [--gas-file F] [--max-stale-days 30|off]
            [--no-sensitivity]

  --snapshot        default data/snapshot_26558577.json; plain or .json.gz
                    (data/snapshot_26564177.json.gz is the fresh block).

  --measure-gas     sample gas over RPC (sizing/gas.py) and write
                    data/gas_<block>.json first; needs RPC_URL and LOGS_RPC_URL.
                    Without it the committed gas file is used, so the rest
                    reproduces from the repository alone.
  --gas-file        gas to charge: data/gas_<block>.json (the receipt
                    estimate, default) or data/gas_simulated_<block>.json
                    (measured by simulated execution, python -m validate).
  --max-stale-days  staleness filter (fetcher/staleness.py), default 30.
                    With the filter on, each depth section also reports
                    the funnel without it and which survivors it removed.

  --no-sensitivity  skip the fee sensitivity (the slowest part).

Writes data/findings_<block>.json and the fee sensitivity charts:
sizing/fee_sensitivity_depth_<D>.svg for the default snapshot,
sizing/fee_sensitivity_<block>_depth_<D>.svg for any other.

For each depth filter in DEPTH_FILTERS: the funnel (sizing/funnel.py) at
real fees, the prices that the pools of the most frequent intermediate
token among the after-gas survivors imply, and the fee sensitivity
(sizing/sensitivity.py).

Every assumption is in ASSUMPTIONS below, which is also written to the
findings file and summarised in README, Trade sizing.
"""

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

from bench import charts
from fetcher import snapshot_file
from fetcher.staleness import DEFAULT_MAX_STALE_DAYS, parse_max_stale_days
from sizing import funnel, gas, sensitivity

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = ROOT / "data" / "snapshot_26558577.json"
CHART_DIR = ROOT / "sizing"
# (label for --min-depth, the same in wei)
DEPTH_FILTERS = [("1", 10 ** 18), ("0.1", 10 ** 17)]

ASSUMPTIONS = [
    "V3 hops use the virtual-reserve model (flag v3_approx), valid only while the trade stays in the "
    "current tick range; each V3 hop's range status is checked from the stored tick data.",
    "V2-style hops are checked with exact on-chain integer getAmountOut (0.3% fee) at floor(x*) and "
    "its neighbours.",
    "Gas price = baseFeePerGas of the snapshot block + a priority fee equal to the median paid by the "
    "sampled swaps (a real searcher bids through a block builder).",
    "Gas = 21,000 + overhead + sum of a per-hop-type cost, from the --gas-file: either medians measured "
    "by simulated execution (overhead = calldata and executor work; make findings uses this), or the "
    "receipt estimate (median gasUsed of 20 sampled single-swap transactions minus 21,000, no overhead).",
    "The input x* is assumed to be held in WETH (no flash-loan fee).",
    "The funnel assumes tokens transfer like plain ERC-20s (no transfer tax, pause or blocklist); "
    "simulated execution (python -m validate) checks this for the loops it executes.",
    "No competition: the cycle is assumed to execute against the snapshot state in the same block.",
    "Fee sensitivity: depth filters use the stored depths (computed at real fees); gas is unchanged.",
    "Staleness: pools whose state last changed more than --max-stale-days before the snapshot block are "
    "excluded. A recent timestamp does not prove a pool is tradable (sync, donations and one-token flash "
    "swaps refresh it), so this is a first filter; simulated execution is the check.",
]


def gas_summary(gas_info: dict) -> dict:
    """The gas fields the findings depend on (samples stay in the gas file)."""
    summary = {}
    for key in ("base_fee_per_gas", "priority_fee_per_gas", "intrinsic_gas", "overhead_gas", "per_hop", "status"):
        if key in gas_info:
            summary[key] = gas_info[key]
    return summary


def gas_path(block: int) -> Path:
    return ROOT / "data" / f"gas_{block}.json"


def measure_gas(snapshot: dict) -> dict:
    """Sample gas over RPC; URLs come from .env and are masked in errors."""
    from dotenv import load_dotenv
    from web3 import Web3

    from fetcher.redact import mask_url, register_url
    load_dotenv(ROOT / ".env")
    url = os.environ["RPC_URL"]
    logs_url = os.environ.get("LOGS_RPC_URL", url)
    register_url(url)
    register_url(logs_url)
    w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60}))
    logs_w3 = Web3(Web3.HTTPProvider(logs_url, request_kwargs={"timeout": 60}))
    result = gas.measure(w3, logs_w3, snapshot)
    result["endpoints"] = {"state": mask_url(url), "logs": mask_url(logs_url)}
    return result


def token_price_text(pool: dict, token: str, decimals: dict[str, int]) -> dict:
    """Price of `token` in units of the pool's other token, from reserves,
    adjusted for decimals."""
    other = pool["token1"]
    token_reserve = Decimal(pool["reserve0"])
    other_reserve = Decimal(pool["reserve1"])
    if pool["token1"] == token:
        other = pool["token0"]
        token_reserve = Decimal(pool["reserve1"])
        other_reserve = Decimal(pool["reserve0"])
    token_units = token_reserve / (Decimal(10) ** decimals[token])
    other_units = other_reserve / (Decimal(10) ** decimals[other])
    return {"other_token": other, "price_in_other_token": f"{other_units / token_units:.6g}"}


def token_pools(snapshot: dict, records: list[dict], token: str) -> list[dict]:
    """Pools touching `token` used by these records, with how many records
    use each and the price each implies."""
    decimals = {}
    symbols = {}
    for entry in snapshot["tokens"]:
        decimals[entry["address"]] = entry["decimals"]
        symbols[entry["address"]] = entry["symbol"]
    uses: dict[int, int] = {}
    for record in records:
        for pool_index in record["pools"]:
            pool = snapshot["pools"][pool_index]
            if token in (pool["token0"], pool["token1"]):
                uses[pool_index] = uses.get(pool_index, 0) + 1
    rows = []
    for pool_index, count in sorted(uses.items(), key=lambda item: -item[1]):
        pool = snapshot["pools"][pool_index]
        row = {"pool": pool["address"], "dex": pool["dex"], "cycles": count,
               "value_weth": pool["value_weth"], "reserve0": pool["reserve0"], "reserve1": pool["reserve1"]}
        row.update(token_price_text(pool, token, decimals))
        row["other_symbol"] = symbols[row["other_token"]]
        rows.append(row)
    return rows


def stale_flag(max_stale_days: int | None) -> str:
    """The solver's --max-stale-days value."""
    if max_stale_days is None:
        return "off"
    return str(max_stale_days)


def cycle_key(record: dict) -> tuple:
    return tuple(record["pools"]), tuple(record["dirs"])


def without_filter(snapshot_path: Path, snapshot: dict, gas_info: dict, label: str, after_gas: list[dict]) -> dict:
    """The same funnel with the staleness filter off, and the after-gas
    survivors the filter removed (with the tokens they pass through)."""
    cycles = funnel.solver_cycles(snapshot_path, label, "off")
    result = funnel.run_funnel(snapshot, cycles, gas_info, 100, exact=True)
    _, unfiltered_after_gas, _ = funnel.stages(result["records"])
    kept = set()
    for record in after_gas:
        kept.add(cycle_key(record))
    removed = []
    for record in unfiltered_after_gas:
        if cycle_key(record) not in kept:
            removed.append(record)
    counts = {}
    for stage, stage_counts in result["counts"].items():
        counts[stage] = stage_counts["cycles"]
    return {"counts": counts, "after_gas_removed_by_filter": len(removed),
            "removed_intermediate_tokens": funnel.intermediate_tokens(snapshot, removed)}


def depth_section(snapshot_path: Path, snapshot: dict, gas_info: dict, label: str, min_depth_wei: int,
                  max_stale_days: int | None, with_sensitivity: bool) -> dict:
    cycles = funnel.solver_cycles(snapshot_path, label, stale_flag(max_stale_days))
    result = funnel.run_funnel(snapshot, cycles, gas_info, 100, exact=True)
    _, after_gas, _ = funnel.stages(result["records"])
    section = {"min_depth_weth": label, "max_hops": funnel.MAX_HOPS, "max_stale_days": stale_flag(max_stale_days),
               "counts": result["counts"], "intermediate_tokens": result["intermediate_tokens"],
               "top": result["top"]}
    if max_stale_days is not None:
        section["without_stale_filter"] = without_filter(snapshot_path, snapshot, gas_info, label, after_gas)
    leaders = result["intermediate_tokens"]["profitable_after_gas"]
    if leaders:
        token = leaders[0]["token"]
        section["leading_token_after_gas"] = {"token": token, "symbol": leaders[0]["symbol"],
                                              "pools": token_pools(snapshot, after_gas, token)}
    if with_sensitivity:
        section["fee_sensitivity"] = sensitivity.run_all(snapshot, gas_info, min_depth_wei, max_stale_days, cycles)
    return section


def chart_path(snapshot_path: Path, block: int, label: str) -> Path:
    if snapshot_path.resolve() == SNAPSHOT_PATH.resolve():
        return CHART_DIR / f"fee_sensitivity_depth_{label}.svg"
    return CHART_DIR / f"fee_sensitivity_{block}_depth_{label}.svg"


def draw_sensitivity(path: Path, label: str, levels: list[dict], note: str) -> None:
    categories = []
    stages = {"negative cycles": [], "profitable after gas": [], "after gas, model valid": []}
    keys = {"negative cycles": "negative_cycles", "profitable after gas": "profitable_after_gas",
            "after gas, model valid": "after_gas_model_valid"}
    for level in levels:
        categories.append(f"{level['fee_percent']}%")
        for name, key in keys.items():
            stages[name].append(level["counts"][key])
    series = []
    for name, values in stages.items():
        series.append({"label": name, "values": values})
    charts.render_categories(path,
                             f"Loops vs pool fees, depth ≥ {label} WETH, k ≤ {funnel.MAX_HOPS}",
                             "every pool's fee, as % of its real fee", categories, "cycles", series,
                             note)


def chart_note(snapshot: dict, gas_info: dict, max_stale_days: int | None) -> str:
    kind = "receipt estimate"
    if "overhead_gas" in gas_info:
        kind = "simulated execution"
    return (f"snapshot {snapshot['block']}; stale filter {stale_flag(max_stale_days)} days; "
            f"gas: {kind}, base fee of the pinned block")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Trade sizing, gas and the findings funnel.")
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT_PATH, help="plain or .json.gz snapshot")
    parser.add_argument("--no-sensitivity", action="store_true", help="skip the fee sensitivity")
    parser.add_argument("--measure-gas", action="store_true", help="sample gas over RPC first")
    parser.add_argument("--gas-file", type=Path, help="gas file to charge (default data/gas_<block>.json)")
    parser.add_argument("--max-stale-days", default=str(DEFAULT_MAX_STALE_DAYS),
                        help="staleness filter in whole days, or off")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    snapshot = snapshot_file.load(args.snapshot)
    max_stale_days = parse_max_stale_days(args.max_stale_days)
    path = gas_path(snapshot["block"])
    if args.measure_gas:
        path.write_text(json.dumps(measure_gas(snapshot), indent=1) + "\n", encoding="utf-8")
    if args.gas_file is not None:
        path = args.gas_file
    gas_info = json.loads(path.read_text(encoding="utf-8"))
    findings = {
        "block": snapshot["block"],
        "snapshot": args.snapshot.name,
        "start": funnel.START,
        "assumptions": ASSUMPTIONS,
        "gas": gas_summary(gas_info),
        "gas_file": path.name,
        "depth_filters": [],
    }
    for label, min_depth_wei in DEPTH_FILTERS:
        section = depth_section(args.snapshot, snapshot, gas_info, label, min_depth_wei, max_stale_days,
                                not args.no_sensitivity)
        findings["depth_filters"].append(section)
        if not args.no_sensitivity:
            draw_sensitivity(chart_path(args.snapshot, snapshot["block"], label), label,
                             section["fee_sensitivity"], chart_note(snapshot, gas_info, max_stale_days))
        print(f"depth >= {label}: {json.dumps(section['counts'])}", flush=True)
    out = ROOT / "data" / f"findings_{snapshot['block']}.json"
    out.write_text(json.dumps(findings, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
