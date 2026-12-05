"""The findings funnel: negative cycles -> profitable at x* -> profitable after gas.

For one depth filter:
  1. negative cycles: the C++ solver (plain DFS, negative cycles only)
     on the snapshot with --min-weth 0 --min-depth D, k = MAX_HOPS, start WETH,
     and the staleness filter (--max-stale-days);
  2. each cycle is sized (sizing/compose.py): x* = floor of the optimum
     input, gross profit at x*:
       V2-style only: exact on-chain integer profit (sizing/exact_v2.py);
       any V3 hop:    the virtual-reserve model, flagged "v3_approx", with
                      each V3 hop's range status (sizing/v3range.py);
     "profitable at x*" means gross profit > 0 wei;
  3. net = gross - gas cost (sizing/gas.py); "profitable after gas" means
     net > 0. Every V3 status is kept, so a reader can see how many
     survivors rest on the model being valid;
  4. "after gas, model valid": profitable after gas and every hop either
     V2-style (exact) or a V3 hop whose trade stays within its tick range.
     Cycles flagged exceeds_range, beyond_tick_data or no_tick_data drop
     out here: their profit comes from a model that does not hold at x*.
"""

import json
import subprocess
import tempfile
from fractions import Fraction
from math import floor
from pathlib import Path

from bench.solvers import find_solver
from sizing import exact_v2, gas, v3range
from sizing.compose import PIPS_PER_BPS, Hop, compose, hop_map, is_profitable, model_profit, optimal_input_floor

MAX_HOPS = 5
TOP = 10
TOP_TOKENS = 5
WEI_PER_WETH = 10 ** 18
START = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"  # mainnet WETH


def weth(wei: int) -> str:
    """Signed exact WETH decimal string (fetcher.liquidity.format_weth is
    for non-negative amounts only)."""
    sign = ""
    if wei < 0:
        sign = "-"
        wei = -wei
    return f"{sign}{wei // WEI_PER_WETH}.{wei % WEI_PER_WETH:018d}"


def solver_cycles(snapshot_path: Path, min_depth: str, max_stale_days: str) -> list[dict]:
    """Negative cycles from the C++ solver, as its JSON records.
    max_stale_days: whole days, or "off" (fetcher/staleness.py)."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "cycles.json"
        subprocess.run([str(find_solver()), "dfs", "--snapshot", str(snapshot_path), "--start", START,
                        "--k", str(MAX_HOPS), "--min-weth", "0", "--min-depth", min_depth,
                        "--max-stale-days", max_stale_days, "--runs", "1", "--out", str(out)],
                       check=True, capture_output=True, text=True)
        return json.loads(out.read_text(encoding="utf-8"))


def make_hops(snapshot: dict, cycle: dict, fee_percent: int) -> list[Hop]:
    """The cycle's hops; fees scaled to fee_percent of their real value."""
    hops = []
    for pool_index, direction in zip(cycle["pools"], cycle["dirs"]):
        pool = snapshot["pools"][pool_index]
        reserve0 = int(pool["reserve0"])
        reserve1 = int(pool["reserve1"])
        reserve_in = reserve0
        reserve_out = reserve1
        if direction == 1:
            reserve_in = reserve1
            reserve_out = reserve0
        fee_pips = pool["fee_bps"] * PIPS_PER_BPS * fee_percent // 100
        hops.append(Hop(pool_index, direction, reserve_in, reserve_out, fee_pips, pool["model"]))
    return hops


def hop_inputs(hops: list[Hop], amount_in: int) -> list[Fraction]:
    """Model amount entering each hop when amount_in enters the first."""
    inputs = []
    amount = Fraction(amount_in)
    for hop in hops:
        inputs.append(amount)
        single = hop_map(hop)
        amount = Fraction(single.a * amount, single.b + single.c * amount)
    return inputs


def v3_statuses(snapshot: dict, hops: list[Hop], amount_in: int) -> list[str | None]:
    """Range status per hop (None for V2-style hops)."""
    statuses = []
    for hop, entering in zip(hops, hop_inputs(hops, amount_in)):
        if hop.model == "v2":
            statuses.append(None)
            continue
        statuses.append(v3range.hop_status(snapshot["pools"][hop.pool], hop, entering))
    return statuses


def gross_profit(hops: list[Hop], x_floor: int, exact: bool) -> tuple[int, int, str]:
    """(input, gross profit in wei, method). exact=True and every hop
    V2-style: on-chain integer optimum near floor(x*). Otherwise the model
    profit at floor(x*), rounded down."""
    all_v2 = True
    for hop in hops:
        if hop.model != "v2":
            all_v2 = False
    f = compose(hops)
    if exact and all_v2:
        amount_in, profit = exact_v2.integer_optimum(hops, x_floor)
        return amount_in, profit, "v2_exact"
    return x_floor, floor(model_profit(f, x_floor)), "model"


def size_cycle(snapshot: dict, cycle: dict, gas_info: dict, fee_percent: int, exact: bool) -> dict:
    hops = make_hops(snapshot, cycle, fee_percent)
    f = compose(hops)
    record = {"pools": cycle["pools"], "dirs": cycle["dirs"], "tokens": cycle["tokens"],
              "sum_w": cycle.get("sum_w"), "profitable_model": is_profitable(f)}
    x_floor = optimal_input_floor(f)
    amount_in, gross, method = gross_profit(hops, x_floor, exact)
    models = []
    for hop in hops:
        models.append(hop.model)
    cost = gas.gas_cost_wei(gas_info, models)
    statuses = v3_statuses(snapshot, hops, amount_in)
    record.update({
        "x_star_wei": amount_in,
        "gross_wei": gross,
        "gas_units": gas.cycle_gas(gas_info, models),
        "gas_cost_wei": cost,
        "net_wei": gross - cost,
        "method": method,
        "v3_status": statuses,
        "flags": cycle_flags(statuses),
    })
    return record


def cycle_flags(statuses: list[str | None]) -> list[str]:
    flags = []
    for status in statuses:
        if status is None:
            continue
        if "v3_approx" not in flags:
            flags.append("v3_approx")
        if status != "within_range" and status not in flags:
            flags.append(status)
    return flags


def stage_counts(records: list[dict]) -> dict:
    """How many records, and how many of them rely on V3 assumptions."""
    counts = {"cycles": len(records), "v3_approx": 0, "exceeds_range": 0,
              "beyond_tick_data": 0, "no_tick_data": 0, "all_v2_exact": 0}
    for record in records:
        if record["method"] == "v2_exact":
            counts["all_v2_exact"] += 1
        for flag in record["flags"]:
            counts[flag] += 1
    return counts


def model_valid(record: dict) -> bool:
    """True if no hop's sizing relies on a model that fails at x*."""
    for flag in record["flags"]:
        if flag != "v3_approx":
            return False
    return True


def stages(records: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    profitable = []
    after_gas = []
    valid = []
    for record in records:
        if record["gross_wei"] <= 0:
            continue
        profitable.append(record)
        if record["net_wei"] <= 0:
            continue
        after_gas.append(record)
        if model_valid(record):
            valid.append(record)
    return profitable, after_gas, valid


def describe(snapshot: dict, record: dict) -> dict:
    """A cycle as a reader wants it: tokens, and per hop DEX, fee, depth."""
    symbols = {}
    for token in snapshot["tokens"]:
        symbols[token["address"]] = token["symbol"]
    hops = []
    for index, (pool_index, direction) in enumerate(zip(record["pools"], record["dirs"])):
        pool = snapshot["pools"][pool_index]
        hops.append({
            "pool": pool["address"],
            "dex": pool["dex"],
            "fee_bps": pool["fee_bps"],
            "depth_1pct_weth": pool["depth_1pct_weth"][direction],
            "from": symbols[record["tokens"][index]],
            "to": symbols[record["tokens"][index + 1]],
            "v3_status": record["v3_status"][index],
        })
    path = []
    for token in record["tokens"]:
        path.append(symbols[token])
    return {
        "path": " -> ".join(path),
        "hops": hops,
        "x_star_weth": weth(record["x_star_wei"]),
        "gross_profit_weth": weth(record["gross_wei"]),
        "gas_units": record["gas_units"],
        "gas_cost_weth": weth(record["gas_cost_wei"]),
        "net_profit_weth": weth(record["net_wei"]),
        "method": record["method"],
        "flags": record["flags"],
        "sum_w": record["sum_w"],
    }


def top(snapshot: dict, records: list[dict], key: str, reverse: bool) -> list[dict]:
    ordered = sorted(records, key=lambda record: record[key], reverse=reverse)
    described = []
    for record in ordered[:TOP]:
        described.append(describe(snapshot, record))
    return described


def intermediate_tokens(snapshot: dict, records: list[dict]) -> list[dict]:
    """The TOP_TOKENS tokens (other than the start) that the most records
    pass through, with how many records each is in."""
    counts: dict[str, int] = {}
    for record in records:
        for token in set(record["tokens"][1:-1]):
            counts[token] = counts.get(token, 0) + 1
    symbols = {}
    for token in snapshot["tokens"]:
        symbols[token["address"]] = token["symbol"]
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    result = []
    for token, count in ordered[:TOP_TOKENS]:
        result.append({"token": token, "symbol": symbols[token], "cycles": count})
    return result


def run_funnel(snapshot: dict, cycles: list[dict], gas_info: dict, fee_percent: int, exact: bool) -> dict:
    """Size every cycle and split them into the funnel stages."""
    records = []
    for cycle in cycles:
        records.append(size_cycle(snapshot, cycle, gas_info, fee_percent, exact))
    profitable, after_gas, valid = stages(records)
    return {
        "records": records,
        "counts": {
            "negative_cycles": stage_counts(records),
            "profitable_at_x_star": stage_counts(profitable),
            "profitable_after_gas": stage_counts(after_gas),
            "after_gas_model_valid": stage_counts(valid),
        },
        "intermediate_tokens": {
            "negative_cycles": intermediate_tokens(snapshot, records),
            "profitable_at_x_star": intermediate_tokens(snapshot, profitable),
            "profitable_after_gas": intermediate_tokens(snapshot, after_gas),
            "after_gas_model_valid": intermediate_tokens(snapshot, valid),
        },
        "top": {
            "negative_cycles_by_weight": top(snapshot, records, "sum_w", False),
            "profitable_at_x_star_by_gross": top(snapshot, profitable, "gross_wei", True),
            "profitable_after_gas_by_net": top(snapshot, after_gas, "net_wei", True),
            "after_gas_model_valid_by_net": top(snapshot, valid, "net_wei", True),
        },
    }
