"""Batched eth_call through Multicall3.aggregate3.

One aggregate3 request carries hundreds of calls, which keeps us under public
RPC rate limits. Every request is pinned to the same block so all data in a
snapshot describes one consistent chain state.
"""

import logging
import time
from dataclasses import dataclass

from eth_abi import decode
from web3 import Web3

from fetcher.abi import (
    AGGREGATE3_INPUT_TYPE,
    AGGREGATE3_OUTPUT_TYPE,
    MULTICALL3_AGGREGATE3,
    encode_call,
)
from fetcher.config import MULTICALL3_ADDRESS

logger = logging.getLogger(__name__)

BACKOFF_BASE_SECONDS = 1.0


@dataclass
class Call:
    target: str
    data: bytes


@dataclass
class CallResult:
    success: bool
    data: bytes


class MulticallClient:
    """Sends calls in batches at a fixed block and counts RPC requests.

    The request counter and timer exist so benchmarks report measured RPC
    usage and RPC waiting time, including retries, instead of estimates.
    """

    def __init__(self, w3: Web3, block: int, batch_size: int, max_retries: int) -> None:
        self.w3 = w3
        self.block = block
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.rpc_requests = 0
        self.rpc_seconds = 0.0

    def run(self, calls: list[Call]) -> list[CallResult]:
        """Run all calls; results come back in the same order as the calls."""
        results: list[CallResult] = []
        for start in range(0, len(calls), self.batch_size):
            batch = calls[start:start + self.batch_size]
            results.extend(self._run_batch(batch))
        return results

    def _run_batch(self, calls: list[Call]) -> list[CallResult]:
        """Try a batch, retry with backoff, then split it in half.

        Public RPCs fail in two ways: temporary rate limits (fixed by waiting)
        and requests that are too large (fixed by sending less). Retrying
        handles the first, splitting handles the second.
        """
        attempts = 1 + self.max_retries
        for attempt in range(attempts):
            try:
                return self._send(calls)
            except Exception as error:
                # RPC failures arrive as many exception types (HTTP, timeout,
                # JSON-RPC error), so we catch broadly and log what it was.
                logger.warning(
                    "batch of %d calls failed (attempt %d/%d): %s",
                    len(calls), attempt + 1, attempts, error,
                )
                if attempt + 1 < attempts:
                    time.sleep(BACKOFF_BASE_SECONDS * (2 ** attempt))

        if len(calls) == 1:
            raise RuntimeError(f"single call to {calls[0].target} kept failing")

        middle = len(calls) // 2
        logger.warning("splitting batch of %d calls in half", len(calls))
        first_half = self._run_batch(calls[:middle])
        second_half = self._run_batch(calls[middle:])
        return first_half + second_half

    def _send(self, calls: list[Call]) -> list[CallResult]:
        """One aggregate3 eth_call. allowFailure=true so one bad call
        does not revert the whole batch."""
        self.rpc_requests += 1
        call_tuples = []
        for call in calls:
            call_tuples.append((call.target, True, call.data))
        payload = encode_call(MULTICALL3_AGGREGATE3, [AGGREGATE3_INPUT_TYPE], [call_tuples])
        request_start = time.perf_counter()
        try:
            raw = self.w3.eth.call(
                {"to": MULTICALL3_ADDRESS, "data": payload},
                block_identifier=self.block,
            )
        finally:
            self.rpc_seconds += time.perf_counter() - request_start
        decoded = decode([AGGREGATE3_OUTPUT_TYPE], raw)[0]
        results = []
        for success, data in decoded:
            results.append(CallResult(success=success, data=data))
        return results
