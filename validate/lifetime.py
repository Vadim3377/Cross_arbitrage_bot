"""Opportunity lifetime: python -m validate.lifetime [--top 20] [--blocks 10]

Needs LOGS_RPC_URL (Infura, an archive endpoint: historical state).

Loops: the TOP loops with the highest simulated net profit at the fresh
block N = 26,564,177, from data/validation_fresh_26564177.json (its depth_1
and depth_0.1 sets, deduplicated by pools and directions; profitable after
simulated gas at their model x*).

For each loop, at the same input:
  1. re-simulate at N through Infura (a check: the fresh run used publicnode,
     so the result must be identical);
  2. simulate at N+1, N+2, ... N+BLOCKS, stopping at the first block where
     the simulation reverts or the net profit is <= 0. An eth_call "at block
     B" runs on the state at the end of B, i.e. a trade placed first in B+1.

Net profit at block B = final WETH - input - transaction gas x (baseFeePerGas
of B + the priority fee of data/gas_simulated_26564177.json), the same rule
as validate/run.py at N.

Lifetime = V - N, where V is the first block where the loop has vanished:
the number of consecutive block states, starting at N, in which it was
still profitable. A loop that survives N+BLOCKS is reported as "> BLOCKS"
(censored).

What closed it: the Swap events (Uniswap V2 and V3 signatures) in block V
on the loop's pools (one eth_getLogs per distinct V, all those loops' pools
at once). A transaction with Swaps on two or more of the loop's pools is
flagged as a likely competing arbitrage, and its sender and target are read
(eth_getTransactionByHash). If the gross output at V equals the one at V-1,
nothing on the loop's pools changed and the base fee closed it.

Writes data/lifetime_26564177.json.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import snapshot_file
from fetcher.redact import install_log_redaction, mask_url, register_url
from simulate import run as sim
from sizing.gas import V2_SWAP as V2_SWAP_HEX, V3_SWAP as V3_SWAP_HEX

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BLOCK = 26564177
SNAPSHOT = DATA / f"snapshot_{BLOCK}.json.gz"
VALIDATION = DATA / f"validation_fresh_{BLOCK}.json"
GAS_FILE = DATA / f"gas_simulated_{BLOCK}.json"
TOP = 20
BLOCKS = 10
# Upper bound on requests for one run: TOP x (BLOCKS + 1) simulations,
# BLOCKS + 1 headers, at most BLOCKS log queries, and a few transactions.
MAX_REQUESTS = 400
V2_SWAP = "0x" + V2_SWAP_HEX
V3_SWAP = "0x" + V3_SWAP_HEX


def loop_key(row: dict) -> tuple:
    return tuple(row["pools"]), tuple(row["dirs"])


def top_loops(validation: dict, gas_price: int, top: int) -> list[dict]:
    """The `top` loops with the highest simulated net at N, deduplicated."""
    best: dict[tuple, dict] = {}
    for set_name in ("depth_1", "depth_0.1"):
        for row in validation["sets"][set_name]:
            result = row["simulation"]
            if not result["ok"]:
                continue
            net = result["final_balance"] - row["amount_in_wei"] - result["transaction_gas"] * gas_price
            if net <= 0:
                continue
            key = loop_key(row)
            if key not in best:
                best[key] = {"row": row, "net_at_n_validation": net, "sets": []}
            best[key]["sets"].append(set_name)
    ordered = sorted(best.values(), key=lambda item: -item["net_at_n_validation"])
    return ordered[:top]


def base_fees(rpc: sim.CountingRpc, first: int, last: int) -> dict[int, int]:
    fees = {}
    for block in range(first, last + 1):
        header = rpc.request("eth_getBlockByNumber", [hex(block), False])["result"]
        fees[block] = int(header["baseFeePerGas"], 16)
    return fees


def run_block(rpc, block: int, hops: list[tuple], amount_in: int, gas_price: int) -> dict:
    result = sim.simulate(rpc, block, hops, amount_in)
    entry = {"block": block, "ok": result["ok"]}
    if not result["ok"]:
        entry["revert_text"] = result["revert_text"]
        entry["failed_hop"] = result["failed_hop"]
        return entry
    entry.update({"final_balance_wei": result["final_balance"], "transaction_gas": result["transaction_gas"],
                  "gas_price_wei": gas_price,
                  "net_wei": result["final_balance"] - amount_in - result["transaction_gas"] * gas_price})
    return entry


def follow_loop(rpc, snapshot: dict, item: dict, fees: dict[int, int], priority: int, blocks: int) -> dict:
    row = item["row"]
    hops = sim.hops_for(snapshot, row)
    amount_in = row["amount_in_wei"]
    trace = []
    vanished_at = None
    for block in range(BLOCK, BLOCK + blocks + 1):
        entry = run_block(rpc, block, hops, amount_in, fees[block] + priority)
        trace.append(entry)
        if block == BLOCK:
            continue
        if not entry["ok"] or entry["net_wei"] <= 0:
            vanished_at = block
            break
    first = trace[0]
    validation_final = row["simulation"]["final_balance"]
    record = {
        "path": row["path"],
        "pools": [snapshot["pools"][index]["address"] for index in row["pools"]],
        "pool_indices": row["pools"],
        "dirs": row["dirs"],
        "models": row["models"],
        "flags": row.get("flags", []),
        "in_sets": item["sets"],
        "amount_in_wei": amount_in,
        "net_at_n_validation_wei": item["net_at_n_validation"],
        "infura_matches_validation_at_n": first["ok"] and first["final_balance_wei"] == validation_final,
        "trace": trace,
        "vanished_at_block": vanished_at,
    }
    if vanished_at is None:
        record["lifetime_blocks"] = f"> {blocks}"
        record["censored"] = True
    else:
        record["lifetime_blocks"] = vanished_at - BLOCK
        record["censored"] = False
        last = trace[-1]
        before = trace[-2]
        if not last["ok"]:
            record["closed_by"] = f"revert: {last['revert_text']}"
        elif last["final_balance_wei"] == before["final_balance_wei"]:
            record["closed_by"] = "gas price (gross output unchanged)"
        else:
            record["closed_by"] = "output fell (state of the loop's pools changed)"
            record["gross_change_wei"] = last["final_balance_wei"] - before["final_balance_wei"]
    return record


def hex_text(value) -> str:
    if isinstance(value, str):
        return value.lower()
    return "0x" + bytes(value).hex()


def swaps_in_block(rpc, block: int, pools: list[str]) -> list[dict]:
    """Swap logs (V2 and V3) of these pools in one block."""
    params = {"fromBlock": hex(block), "toBlock": hex(block), "address": pools, "topics": [[V2_SWAP, V3_SWAP]]}
    response = rpc.request("eth_getLogs", [params])
    if "error" in response:
        raise RuntimeError(f"eth_getLogs failed at block {block}: {response['error']}")
    logs = []
    for log in response["result"]:
        logs.append({"pool": Web3.to_checksum_address(log["address"]),
                     "transaction_hash": hex_text(log["transactionHash"]),
                     "transaction_index": int(log["transactionIndex"], 16),
                     "log_index": int(log["logIndex"], 16),
                     "event": "v2_swap" if hex_text(log["topics"][0]) == V2_SWAP else "v3_swap"})
    return logs


def closing_transactions(record: dict, logs: list[dict]) -> list[dict]:
    """The block's transactions that swapped on this loop's pools."""
    loop_pools = {address.lower() for address in record["pools"]}
    by_tx: dict[str, dict] = {}
    for log in logs:
        if log["pool"].lower() not in loop_pools:
            continue
        tx = by_tx.setdefault(log["transaction_hash"], {"transaction_hash": log["transaction_hash"],
                                                        "transaction_index": log["transaction_index"],
                                                        "loop_pools_swapped": [], "swap_logs": 0})
        tx["swap_logs"] += 1
        if log["pool"] not in tx["loop_pools_swapped"]:
            tx["loop_pools_swapped"].append(log["pool"])
    result = sorted(by_tx.values(), key=lambda tx: tx["transaction_index"])
    for tx in result:
        tx["touches_several_loop_pools"] = len(tx["loop_pools_swapped"]) >= 2
    return result


def explain(rpc, records: list[dict]) -> None:
    """Attach the closing block's swaps on each vanished loop's pools."""
    by_block: dict[int, set[str]] = {}
    for record in records:
        if record["vanished_at_block"] is not None:
            by_block.setdefault(record["vanished_at_block"], set()).update(record["pools"])
    logs_by_block = {}
    for block, pools in sorted(by_block.items()):
        logs_by_block[block] = swaps_in_block(rpc, block, sorted(pools))
    senders: dict[str, dict] = {}
    for record in records:
        block = record["vanished_at_block"]
        if block is None:
            continue
        txs = closing_transactions(record, logs_by_block[block])
        record["closing_block_swaps"] = txs
        record["closing_tx_touches_several_loop_pools"] = any(tx["touches_several_loop_pools"] for tx in txs)
        for tx in txs:
            if not tx["touches_several_loop_pools"]:
                continue
            if tx["transaction_hash"] not in senders:
                response = rpc.request("eth_getTransactionByHash", [tx["transaction_hash"]])["result"]
                senders[tx["transaction_hash"]] = {"from": Web3.to_checksum_address(response["from"]),
                                                   "to": Web3.to_checksum_address(response["to"])}
            tx.update(senders[tx["transaction_hash"]])


def table(records: list[dict]) -> list[dict]:
    rows = []
    for rank, record in enumerate(records, 1):
        closing = record.get("closing_block_swaps", [])
        several = [tx["transaction_hash"] for tx in closing if tx["touches_several_loop_pools"]]
        rows.append({"rank": rank, "path": record["path"], "net_at_n_weth": record["net_at_n_validation_wei"] / 1e18,
                     "lifetime_blocks": record["lifetime_blocks"], "vanished_at": record["vanished_at_block"],
                     "closed_by": record.get("closed_by"), "closing_swap_txs": len(closing),
                     "multi_pool_txs": several})
    return rows


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Re-simulate the top loops of block 26564177 over the next blocks.")
    parser.add_argument("--top", type=int, default=TOP)
    parser.add_argument("--blocks", type=int, default=BLOCKS)
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    args = parser.parse_args(argv)
    install_log_redaction()
    load_dotenv(ROOT / ".env")
    url = os.environ["LOGS_RPC_URL"]
    register_url(url)
    rpc = sim.CountingRpc(Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60})), args.max_requests)
    started = time.perf_counter()
    snapshot = snapshot_file.load(SNAPSHOT)
    validation = json.loads(VALIDATION.read_text(encoding="utf-8"))
    gas = json.loads(GAS_FILE.read_text(encoding="utf-8"))
    priority = int(gas["priority_fee_per_gas"])
    gas_price_n = validation["gas_simulated"]["base_fee_per_gas"] + priority
    loops = top_loops(validation, gas_price_n, args.top)
    fees = base_fees(rpc, BLOCK, BLOCK + args.blocks)
    if fees[BLOCK] != validation["gas_simulated"]["base_fee_per_gas"]:
        raise RuntimeError("base fee at N differs from the validation run")
    records = []
    for item in loops:
        records.append(follow_loop(rpc, snapshot, item, fees, priority, args.blocks))
        last = records[-1]
        print(f"{len(records):2d} {last['path']}: lifetime {last['lifetime_blocks']} "
              f"({last.get('closed_by', 'survived')}); requests so far {rpc.requests}", flush=True)
    simulation_requests = dict(rpc.by_method)
    explain(rpc, records)
    report = {
        "block": BLOCK, "endpoint": mask_url(url), "top": args.top, "blocks_followed": args.blocks,
        "selection": "highest simulated net at N among data/validation_fresh_26564177.json sets depth_1 and "
                     "depth_0.1 (deduplicated), at their model x*",
        "net_rule": "final WETH - input - transaction gas x (baseFeePerGas of the block + priority fee)",
        "priority_fee_per_gas": priority, "base_fee_per_gas": {str(block): fee for block, fee in fees.items()},
        "rpc_requests": rpc.requests, "rpc_requests_by_method": rpc.by_method,
        "rpc_requests_before_log_analysis": simulation_requests,
        "seconds": round(time.perf_counter() - started, 1),
        "table": table(records), "loops": records,
    }
    out = DATA / f"lifetime_{BLOCK}.json"
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"rpc_requests": rpc.requests, "by_method": rpc.by_method, "seconds": report["seconds"]}))
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
