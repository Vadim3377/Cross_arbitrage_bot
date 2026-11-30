"""Batched eth_call through Multicall3.aggregate3.

Batching keeps the number of RPC requests low enough for public endpoints.

TODO (Phase 1): batching, retry with backoff, split failed batches in half.
"""
