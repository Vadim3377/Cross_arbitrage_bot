"""Gas: price from the pinned block, gas per hop from real swap receipts.

A receipt ESTIMATE. The funnel now charges the gas measured by simulated
execution (validate/run.py, data/gas_simulated_<block>.json, same format
plus overhead_gas); this estimate is kept for comparison. How it is measured (python -m sizing.run --measure-gas, needs
RPC_URL and LOGS_RPC_URL; the result is committed as data/gas_<block>.json
so everything after it reproduces without RPC):

  1. base fee: baseFeePerGas from the header of the snapshot's block.
  2. swap samples: Swap logs (V2 and V3 signatures) in the SAMPLE_BLOCKS
     blocks ending at the snapshot block, from pools in the snapshot (so
     the pool really is Uniswap V2 / SushiSwap / Uniswap V3). In log order,
     a transaction qualifies if its receipt holds exactly one Swap log and
     otherwise only the events a plain swap emits (ERC-20 Transfer and
     Approval, V2 Sync, WETH Deposit and Withdrawal). The first
     SAMPLES_PER_TYPE of each type are kept; their hashes are recorded.
  3. gas per hop = median gasUsed of a type's samples minus the 21,000
     intrinsic gas every transaction pays once. A cycle of h hops is
     costed 21,000 + sum of its hops' gas. The samples include a router's
     overhead, which an arbitrage contract also pays per hop in some form.
  4. priority fee: ASSUMPTION that we pay the median priority fee the
     sampled swaps paid (effectiveGasPrice - that block's base fee). A
     searcher in practice bids through a block builder, which this does
     not model.
"""

import statistics

from web3 import Web3

INTRINSIC_GAS = 21_000
SAMPLE_BLOCKS = 50
SAMPLES_PER_TYPE = 20



def normalise(value) -> str:
    """Topics and hashes come back as HexBytes or str depending on the
    call; compare as lowercase hex without the 0x prefix."""
    if isinstance(value, str):
        text = value
    else:
        text = value.hex()
    return text.lower().removeprefix("0x")


def event_topic(signature: str) -> str:
    return normalise(Web3.keccak(text=signature))


V2_SWAP = event_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
V3_SWAP = event_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
PLAIN_SWAP_EVENTS = {
    event_topic("Transfer(address,address,uint256)"),
    event_topic("Approval(address,address,uint256)"),
    event_topic("Sync(uint112,uint112)"),
    event_topic("Deposit(address,uint256)"),
    event_topic("Withdrawal(address,uint256)"),
}
SWAP_TYPE = {V2_SWAP: "v2", V3_SWAP: "v3_virtual"}


def pool_models(snapshot: dict) -> dict[str, str]:
    models = {}
    for pool in snapshot["pools"]:
        models[pool["address"].lower()] = pool["model"]
    return models


def swap_logs(logs_w3: Web3, last_block: int) -> list:
    first = last_block - SAMPLE_BLOCKS + 1
    return logs_w3.eth.get_logs({"fromBlock": first, "toBlock": last_block,
                                 "topics": [["0x" + V2_SWAP, "0x" + V3_SWAP]]})


def candidate_transactions(logs: list, models: dict[str, str]) -> list[tuple[str, str]]:
    """(tx hash, model) for txs whose Swap log comes from a snapshot pool of
    the matching model, in log order, each tx once."""
    seen = set()
    candidates = []
    for log in logs:
        model = SWAP_TYPE[normalise(log["topics"][0])]
        address = log["address"].lower()
        tx_hash = normalise(log["transactionHash"])
        if tx_hash in seen:
            continue
        seen.add(tx_hash)
        if models.get(address) == model:
            candidates.append(("0x" + tx_hash, model))
    return candidates


def is_plain_single_swap(receipt) -> bool:
    swaps = 0
    for log in receipt["logs"]:
        if not log["topics"]:
            return False
        topic = normalise(log["topics"][0])
        if topic in SWAP_TYPE:
            swaps += 1
        elif topic not in PLAIN_SWAP_EVENTS:
            return False
    return swaps == 1


def sample_swaps(w3: Web3, logs_w3: Web3, snapshot: dict, block: int) -> dict[str, list[dict]]:
    """Up to SAMPLES_PER_TYPE qualifying transactions per model."""
    samples: dict[str, list[dict]] = {"v2": [], "v3_virtual": []}
    base_fees: dict[int, int] = {}
    for tx_hash, model in candidate_transactions(swap_logs(logs_w3, block), pool_models(snapshot)):
        if len(samples[model]) >= SAMPLES_PER_TYPE:
            continue
        receipt = w3.eth.get_transaction_receipt(tx_hash)
        if receipt["status"] != 1 or not is_plain_single_swap(receipt):
            continue
        number = receipt["blockNumber"]
        if number not in base_fees:
            base_fees[number] = w3.eth.get_block(number)["baseFeePerGas"]
        samples[model].append({
            "tx": tx_hash,
            "block": number,
            "gas_used": receipt["gasUsed"],
            "effective_gas_price": receipt["effectiveGasPrice"],
            "priority_fee": receipt["effectiveGasPrice"] - base_fees[number],
        })
    return samples


def summarise(base_fee: int, samples: dict[str, list[dict]]) -> dict:
    """Per-hop gas per model, and the priority-fee assumption."""
    per_hop = {}
    for model, rows in samples.items():
        used = []
        for row in rows:
            used.append(row["gas_used"])
        per_hop[model] = {
            "samples": len(rows),
            "median_gas_used": statistics.median(used),
            "gas_per_hop": statistics.median(used) - INTRINSIC_GAS,
        }
    tips = []
    for rows in samples.values():
        for row in rows:
            tips.append(row["priority_fee"])
    return {
        "base_fee_per_gas": base_fee,
        "priority_fee_per_gas": statistics.median(tips),
        "intrinsic_gas": INTRINSIC_GAS,
        "per_hop": per_hop,
    }


def measure(w3: Web3, logs_w3: Web3, snapshot: dict) -> dict:
    block = snapshot["block"]
    base_fee = w3.eth.get_block(block)["baseFeePerGas"]
    samples = sample_swaps(w3, logs_w3, snapshot, block)
    result = summarise(base_fee, samples)
    result["block"] = block
    result["sample_blocks"] = [block - SAMPLE_BLOCKS + 1, block]
    result["samples"] = samples
    result["status"] = "ESTIMATE: replace with simulated execution (Phase 5)"
    return result


def cycle_gas(gas: dict, models: list[str]) -> int:
    """Gas units for a cycle whose hops have these models: intrinsic gas,
    a fixed overhead if the gas file has one (simulated gas: calldata and the
    executor's own work, simulate/gas.py), and the gas of each hop."""
    total = gas["intrinsic_gas"] + gas.get("overhead_gas", 0)
    for model in models:
        total += gas["per_hop"][model]["gas_per_hop"]
    return int(total)


def gas_cost_wei(gas: dict, models: list[str]) -> int:
    price = gas["base_fee_per_gas"] + gas["priority_fee_per_gas"]
    return int(cycle_gas(gas, models) * price)
