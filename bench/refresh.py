"""State refresh: time to re-read the current state of the top-N pools.

What one refresh does, and what is timed (wall clock, all of it):
  1. pin a block: eth_blockNumber, minus BLOCK_OFFSET_FROM_LATEST, as the
     fetcher does;
  2. read state through Multicall3 at that block, MULTICALL_BATCH_SIZE calls
     per request, batches sent one after another (fetcher/multicall.py):
       V2 pool: getReserves()
       V3 pool: slot0() and liquidity(), enough to recompute its virtual
                reserves (fetcher/v3math.py);
  3. decode every result into the two reserves the solver uses.
Tick data is not re-read: it only feeds the depth estimate, not the edge
weights. The pools are the same depth-ordered prefixes the solver
benchmark uses. Needs RPC_URL (from .env); the endpoint is recorded with
its path masked (fetcher/redact.py).
"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv

from fetcher import abi
from fetcher.config import BLOCK_OFFSET_FROM_LATEST, MAX_BATCH_RETRIES, MODEL_V2, MULTICALL_BATCH_SIZE
from fetcher.multicall import Call, MulticallClient
from fetcher.redact import mask_url, register_url
from fetcher.v3math import virtual_reserves

ROOT = Path(__file__).resolve().parent.parent
RPC_TIMEOUT_SECONDS = 60


def rpc_url_from_env() -> str | None:
    """RPC_URL from the environment or .env; registered for redaction."""
    load_dotenv(ROOT / ".env")
    url = os.environ.get("RPC_URL")
    if url:
        register_url(url)
    return url


def connect(url: str):
    # Imported here so the solver benchmark runs without web3 installed.
    from web3 import Web3
    return Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": RPC_TIMEOUT_SECONDS}))


def state_calls(pools: list[dict]) -> list[Call]:
    """One call per V2 pool, two per V3 pool, in pool order."""
    calls = []
    for pool in pools:
        if pool["model"] == MODEL_V2:
            calls.append(Call(pool["address"], abi.encode_call(abi.PAIR_GET_RESERVES, [], [])))
        else:
            calls.append(Call(pool["address"], abi.encode_call(abi.V3_POOL_SLOT0, [], [])))
            calls.append(Call(pool["address"], abi.encode_call(abi.V3_POOL_LIQUIDITY, [], [])))
    return calls


def decode_reserves(pools: list[dict], results: list) -> tuple[int, int]:
    """Turn results back into reserves. Returns (pools decoded, pools whose
    calls failed). The reserves themselves are not kept: only the time to
    obtain them is measured."""
    decoded = 0
    failed = 0
    position = 0
    for pool in pools:
        if pool["model"] == MODEL_V2:
            result = results[position]
            position += 1
            if not result.success or len(result.data) == 0:
                failed += 1
                continue
            abi.decode_reserves(result.data)
            decoded += 1
            continue
        slot0 = results[position]
        liquidity = results[position + 1]
        position += 2
        if not slot0.success or not liquidity.success or len(slot0.data) == 0 or len(liquidity.data) == 0:
            failed += 1
            continue
        sqrt_price_x96, _tick = abi.decode_slot0(slot0.data)
        amount = abi.decode_uint(liquidity.data)
        if amount > 0 and sqrt_price_x96 > 0:
            virtual_reserves(amount, sqrt_price_x96)
        decoded += 1
    return decoded, failed


def refresh_once(w3, pools: list[dict]) -> dict:
    """One timed refresh of these pools (steps 1-3 of the module docstring)."""
    started = time.perf_counter()
    block = w3.eth.block_number - BLOCK_OFFSET_FROM_LATEST
    client = MulticallClient(w3, block, MULTICALL_BATCH_SIZE, MAX_BATCH_RETRIES)
    calls = state_calls(pools)
    results = client.run(calls)
    decoded, failed = decode_reserves(pools, results)
    seconds = time.perf_counter() - started
    return {
        "seconds": seconds,
        "block": block,
        "calls": len(calls),
        "rpc_requests": client.rpc_requests + 1,
        "retries": client.retries,
        "pools_decoded": decoded,
        "pools_failed": failed,
        "rpc_wait_seconds": client.rpc_seconds,
    }


def endpoint_label(url: str) -> str:
    return mask_url(url)
