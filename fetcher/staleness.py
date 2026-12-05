"""When each pool's state last changed, and the staleness filter.

    python -m fetcher.staleness --snapshot data/snapshot_<block>.json [--endpoint logs]

adds last_update_ts to every pool of an existing snapshot (and block_timestamp
to its header), reading at the snapshot's own block. New snapshots get these
fields from fetcher/discover.py directly. Reading an old block needs an
archive endpoint: --endpoint logs uses LOGS_RPC_URL instead of RPC_URL.

last_update_ts, per pool type:
  V2 / SushiSwap  getReserves().blockTimestampLast: the block time of the
                  pair's last swap, mint, burn or sync;
  Uniswap V3      observations(slot0.observationIndex).blockTimestamp: the
                  pool writes an oracle observation in the first swap of a
                  block that moves the tick, and when in-range liquidity
                  changes. A swap that stays within one tick writes none, so
                  a V3 pool can look older than its last swap.

LIMITATION: a fresh timestamp does not prove a pool is tradable. sync(), a
donation, or a flash swap that borrows and repays one token refreshes
blockTimestampLast without the other token ever moving (README, Findings:
the WETH/USD pair). The filter removes pools that nobody has touched; it is a
first filter, not proof. Simulated execution (simulate/) is the proof.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

from fetcher import abi, snapshot_file
from fetcher.config import MODEL_V2
from fetcher.models import Pool
from fetcher.multicall import Call, MulticallClient
from fetcher.redact import install_log_redaction, mask_url, register_url

DEFAULT_MAX_STALE_DAYS = 30
SECONDS_PER_DAY = 86_400
BATCH_SIZE = 500
MAX_RETRIES = 3
ROOT = Path(__file__).resolve().parent.parent


def is_stale(last_update_ts: int | None, block_timestamp: int, max_stale_days: int | None) -> bool:
    """True if the pool's state is older than max_stale_days at the block.

    max_stale_days None turns the filter off; a pool with no known
    timestamp is not called stale (consumers count those separately).
    """
    if max_stale_days is None or last_update_ts is None:
        return False
    return block_timestamp - last_update_ts > max_stale_days * SECONDS_PER_DAY


def parse_max_stale_days(text: str) -> int | None:
    """--max-stale-days value: a whole number of days, or "off"."""
    if text == "off":
        return None
    days = int(text)
    if days < 0:
        raise ValueError("--max-stale-days must be >= 0 or off")
    return days


def fetch_v3_last_update(client: MulticallClient, pools: list[Pool]) -> dict[str, int]:
    """observations(observationIndex) for each V3 pool: sets last_update_ts.

    One call per V3 pool; V2 pools already have it from getReserves.
    """
    v3_pools = []
    calls = []
    for pool in pools:
        if pool.model != MODEL_V2 and pool.observation_index is not None:
            v3_pools.append(pool)
            calls.append(Call(pool.address, abi.encode_call(abi.V3_POOL_OBSERVATIONS, ["uint256"],
                                                            [pool.observation_index])))
    results = client.run(calls)
    failed = 0
    for pool, result in zip(v3_pools, results):
        if not result.success or len(result.data) == 0:
            failed += 1
            continue
        pool.last_update_ts = abi.decode_observation_timestamp(result.data)
    return {"v3_observation_calls": len(calls), "v3_observation_failed": failed}


def v2_timestamps(client: MulticallClient, pools: list[dict]) -> list[int]:
    """blockTimestampLast of V2 pools; the reserves read must equal the
    snapshot's, which proves the read is at the snapshot's block."""
    calls = []
    for pool in pools:
        calls.append(Call(pool["address"], abi.encode_call(abi.PAIR_GET_RESERVES, [], [])))
    timestamps = []
    for pool, result in zip(pools, client.run(calls)):
        if not result.success:
            raise RuntimeError(f"getReserves failed for {pool['address']}")
        reserve0, reserve1, timestamp = abi.decode_reserves_and_timestamp(result.data)
        if str(reserve0) != pool["reserve0"] or str(reserve1) != pool["reserve1"]:
            raise RuntimeError(f"reserves of {pool['address']} differ from the snapshot: wrong block?")
        timestamps.append(timestamp)
    return timestamps


def v3_timestamps(client: MulticallClient, pools: list[dict]) -> list[int]:
    """slot0 (checked against the snapshot), then observations(observationIndex)."""
    calls = []
    for pool in pools:
        calls.append(Call(pool["address"], abi.encode_call(abi.V3_POOL_SLOT0, [], [])))
    indices = []
    for pool, result in zip(pools, client.run(calls)):
        if not result.success:
            raise RuntimeError(f"slot0 failed for {pool['address']}")
        sqrt_price_x96, _tick = abi.decode_slot0(result.data)
        if str(sqrt_price_x96) != pool["sqrt_price_x96"]:
            raise RuntimeError(f"sqrtPriceX96 of {pool['address']} differs from the snapshot: wrong block?")
        indices.append(abi.decode_slot0_observation_index(result.data))
    calls = []
    for pool, index in zip(pools, indices):
        calls.append(Call(pool["address"], abi.encode_call(abi.V3_POOL_OBSERVATIONS, ["uint256"], [index])))
    timestamps = []
    for pool, result in zip(pools, client.run(calls)):
        if not result.success:
            raise RuntimeError(f"observations failed for {pool['address']}")
        timestamps.append(abi.decode_observation_timestamp(result.data))
    return timestamps


def add_timestamps(client: MulticallClient, snapshot: dict, block_timestamp: int) -> None:
    v2 = []
    v3 = []
    for pool in snapshot["pools"]:
        if pool["model"] == MODEL_V2:
            v2.append(pool)
        else:
            v3.append(pool)
    for pool, timestamp in zip(v2, v2_timestamps(client, v2)):
        pool["last_update_ts"] = timestamp
    for pool, timestamp in zip(v3, v3_timestamps(client, v3)):
        pool["last_update_ts"] = timestamp
    snapshot["block_timestamp"] = block_timestamp


def write_snapshot_dict(path: Path, snapshot: dict) -> None:
    """Same layout as fetcher/discover.py: header keys, then one token and
    one pool per line, block_timestamp right after block."""
    header = {"chain_id": snapshot["chain_id"], "block": snapshot["block"],
              "block_timestamp": snapshot["block_timestamp"], "fetched_at_utc": snapshot["fetched_at_utc"]}
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write("{\n")
        for key, value in header.items():
            file.write(f"  {json.dumps(key)}: {json.dumps(value)},\n")
        for name, items, last in (("tokens", snapshot["tokens"], False), ("pools", snapshot["pools"], True)):
            file.write(f'  "{name}": [\n')
            for index, item in enumerate(items):
                separator = ","
                if index == len(items) - 1:
                    separator = ""
                file.write("    " + json.dumps(item) + separator + "\n")
            if last:
                file.write("  ]\n}\n")
            else:
                file.write("  ],\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Add last_update_ts to an existing snapshot.")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--endpoint", choices=["state", "logs"], default="state",
                        help="state: RPC_URL; logs: LOGS_RPC_URL (an archive endpoint, for old blocks)")
    args = parser.parse_args(argv)
    install_log_redaction()
    load_dotenv(ROOT / ".env")
    url = os.environ["RPC_URL"]
    if args.endpoint == "logs":
        url = os.environ["LOGS_RPC_URL"]
    register_url(url)
    w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 60}))
    snapshot = snapshot_file.load(args.snapshot)
    client = MulticallClient(w3, snapshot["block"], BATCH_SIZE, MAX_RETRIES)
    block_timestamp = w3.eth.get_block(snapshot["block"])["timestamp"]
    add_timestamps(client, snapshot, block_timestamp)
    if args.snapshot.name.endswith(".gz"):
        plain = args.snapshot.with_name(args.snapshot.name[:-3])
        write_snapshot_dict(plain, snapshot)
        snapshot_file.compress(plain, args.snapshot)
        plain.unlink()
    else:
        write_snapshot_dict(args.snapshot, snapshot)
    print(json.dumps({"snapshot": str(args.snapshot), "endpoint": mask_url(url), "block_timestamp": block_timestamp,
                      "pools": len(snapshot["pools"]), "multicall_requests": client.rpc_requests + 1}))


if __name__ == "__main__":
    sys.exit(main())
