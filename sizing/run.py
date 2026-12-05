"""Findings: python -m sizing.run [--measure-gas]

  --measure-gas   sample gas over RPC (sizing/gas.py) and write
                  data/gas_<block>.json first; needs RPC_URL and LOGS_RPC_URL.
                  Without it the committed gas file is used, so the rest
                  reproduces from the repository alone.

Writes data/findings_<block>.json and sizing/fee_sensitivity_depth_<D>.svg.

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
    "Gas per hop = median gasUsed of 20 sampled single-swap transactions per pool type minus 21,000; "
    "cycle gas = 21,000 + sum over hops. An ESTIMATE, to be replaced by simulated execution (Phase 5).",
    "The input x* is assumed to be held in WETH (no flash-loan fee).",
    "Tokens are assumed to transfer like plain ERC-20s (no transfer tax, pause or blocklist); not "
    "verified until simulation (Phase 5).",
    "No competition: the cycle is assumed to execute against the snapshot state in the same block.",
    "Fee sensitivity: depth filters use the stored depths (computed at real fees); gas is unchanged.",
]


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


def depth_section(snapshot: dict, gas_info: dict, label: str, min_depth_wei: int) -> dict:
    cycles = funnel.solver_cycles(SNAPSHOT_PATH, label)
    result = funnel.run_funnel(snapshot, cycles, gas_info, 100, exact=True)
    _, after_gas, _ = funnel.stages(result["records"])
    section = {"min_depth_weth": label, "max_hops": funnel.MAX_HOPS,
               "counts": result["counts"], "intermediate_tokens": result["intermediate_tokens"],
               "top": result["top"]}
    leaders = result["intermediate_tokens"]["profitable_after_gas"]
    if leaders:
        token = leaders[0]["token"]
        section["leading_token_after_gas"] = {"token": token, "symbol": leaders[0]["symbol"],
                                              "pools": token_pools(snapshot, after_gas, token)}
    section["fee_sensitivity"] = sensitivity.run_all(snapshot, gas_info, min_depth_wei, cycles)
    return section


def draw_sensitivity(label: str, levels: list[dict]) -> None:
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
    charts.render_categories(CHART_DIR / f"fee_sensitivity_depth_{label}.svg",
                             f"Loops vs pool fees, depth ≥ {label} WETH, k ≤ {funnel.MAX_HOPS}",
                             "every pool's fee, as % of its real fee", categories, "cycles", series,
                             "snapshot 26558577; gas from the pinned block (estimate)")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Trade sizing, gas and the findings funnel.")
    parser.add_argument("--measure-gas", action="store_true", help="sample gas over RPC first")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    path = gas_path(snapshot["block"])
    if args.measure_gas:
        path.write_text(json.dumps(measure_gas(snapshot), indent=1) + "\n", encoding="utf-8")
    gas_info = json.loads(path.read_text(encoding="utf-8"))
    findings = {
        "block": snapshot["block"],
        "snapshot": SNAPSHOT_PATH.name,
        "start": funnel.START,
        "assumptions": ASSUMPTIONS,
        "gas": {key: gas_info[key] for key in ("base_fee_per_gas", "priority_fee_per_gas",
                                                "intrinsic_gas", "per_hop", "status")},
        "gas_file": path.name,
        "depth_filters": [],
    }
    for label, min_depth_wei in DEPTH_FILTERS:
        section = depth_section(snapshot, gas_info, label, min_depth_wei)
        findings["depth_filters"].append(section)
        draw_sensitivity(label, section["fee_sensitivity"])
        print(f"depth >= {label}: {json.dumps(section['counts'])}", flush=True)
    out = ROOT / "data" / f"findings_{snapshot['block']}.json"
    out.write_text(json.dumps(findings, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
