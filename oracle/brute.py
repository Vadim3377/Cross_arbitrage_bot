"""Brute-force cycle enumeration: the reference answer for the C++ solver.

Usage:
    python -m oracle.brute --snapshot F --start WETH --k 3 --min-weth 1 --out cycles.json

It lists every simple cycle through the start token S with 2..k hops:
  - no token repeats, except returning to S at the end;
  - no pool is used twice (so S->A->S must use two different pools);
  - S->A->B->S and S->B->A->S are different cycles (opposite directions).

It is written to be obviously correct, not fast. The C++ solver must produce
exactly the same cycle set; tests/test_differential.py checks that.

Edge weights use the same floating-point operations, in the same order, as
the C++ code, so the two implementations agree to the last few bits.
"""

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

WETH_DECIMALS = 18
TIMING_RUNS = 5


@dataclass
class Edge:
    """One swap direction through one pool."""

    target: int
    weight: float
    pool: int
    direction: int


@dataclass
class Cycle:
    pools: list[int]
    directions: list[int]
    tokens: list[int]
    sum_w: float


def weth_to_wei(text: str) -> int:
    """Parse "12" or "12.345" (at most 18 decimals) into exact integer wei.

    String parsing instead of float, so a pool worth exactly the threshold is
    compared exactly. The C++ side parses the same way.
    """
    parts = text.split(".")
    if len(parts) > 2:
        raise ValueError(f"not a WETH amount: {text!r}")
    whole = parts[0]
    fraction = ""
    if len(parts) == 2:
        fraction = parts[1]
    if not whole.isdigit() or (fraction != "" and not fraction.isdigit()):
        raise ValueError(f"not a WETH amount: {text!r}")
    if len(fraction) > WETH_DECIMALS:
        raise ValueError(f"more than {WETH_DECIMALS} decimals: {text!r}")
    padded_fraction = fraction.ljust(WETH_DECIMALS, "0")
    return int(whole) * 10**WETH_DECIMALS + int(padded_fraction)


def edge_weight(reserve_in: int, reserve_out: int, fee_bps: int) -> float:
    """w = -ln(gamma * R_out / R_in), gamma = 1 - fee_bps / 10000.

    A cycle whose weights sum below zero multiplies money by more than one
    (at marginal size, before slippage and gas).
    """
    gamma = 1.0 - fee_bps / 10000.0
    rate = gamma * float(reserve_out) / float(reserve_in)
    return -math.log(rate)


def load_snapshot(path: Path) -> dict:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def build_adjacency(snapshot: dict, min_wei: int) -> list[list[Edge]]:
    """Adjacency lists over token indices (position in snapshot["tokens"]).

    Pools worth less than min_wei are skipped. Each kept pool adds two edges:
    direction 0 swaps token0 -> token1, direction 1 swaps token1 -> token0.
    """
    token_index: dict[str, int] = {}
    for index, token in enumerate(snapshot["tokens"]):
        token_index[token["address"]] = index

    adjacency: list[list[Edge]] = []
    for _ in snapshot["tokens"]:
        adjacency.append([])

    for pool_index, pool in enumerate(snapshot["pools"]):
        if weth_to_wei(pool["value_weth"]) < min_wei:
            continue
        token0 = token_index[pool["token0"]]
        token1 = token_index[pool["token1"]]
        reserve0 = int(pool["reserve0"])
        reserve1 = int(pool["reserve1"])
        fee_bps = pool["fee_bps"]
        adjacency[token0].append(Edge(token1, edge_weight(reserve0, reserve1, fee_bps), pool_index, 0))
        adjacency[token1].append(Edge(token0, edge_weight(reserve1, reserve0, fee_bps), pool_index, 1))
    return adjacency


def enumerate_cycles(adjacency: list[list[Edge]], start: int, max_hops: int) -> list[Cycle]:
    """Every simple cycle through `start` with 2..max_hops edges (depth-first)."""
    cycles: list[Cycle] = []
    path_edges: list[Edge] = []
    on_path = [False] * len(adjacency)
    on_path[start] = True

    def extend(token: int) -> None:
        for edge in adjacency[token]:
            if pool_on_path(path_edges, edge.pool):
                continue
            hops = len(path_edges) + 1
            if edge.target == start:
                if hops >= 2:
                    cycles.append(make_cycle(path_edges + [edge], start))
                continue
            if on_path[edge.target] or hops >= max_hops:
                continue
            path_edges.append(edge)
            on_path[edge.target] = True
            extend(edge.target)
            on_path[edge.target] = False
            path_edges.pop()

    extend(start)
    return cycles


def pool_on_path(path_edges: list[Edge], pool: int) -> bool:
    for edge in path_edges:
        if edge.pool == pool:
            return True
    return False


def make_cycle(edges: list[Edge], start: int) -> Cycle:
    """Record a finished cycle. sum_w is added left to right, like the C++ code
    (Python's sum() uses compensated summation, which would differ slightly)."""
    pools: list[int] = []
    directions: list[int] = []
    tokens = [start]
    sum_w = 0.0
    for edge in edges:
        pools.append(edge.pool)
        directions.append(edge.direction)
        tokens.append(edge.target)
        sum_w += edge.weight
    return Cycle(pools, directions, tokens, sum_w)


def canonical_order(cycles: list[Cycle]) -> list[Cycle]:
    """Sort by (number of hops, pool indices, directions): same order as C++."""
    return sorted(cycles, key=lambda cycle: (len(cycle.pools), cycle.pools, cycle.directions))


def find_start(snapshot: dict, symbol: str) -> int:
    for index, token in enumerate(snapshot["tokens"]):
        if token["symbol"] == symbol:
            return index
    raise ValueError(f"start token {symbol!r} is not in the snapshot")


def find_cycles(snapshot: dict, start_symbol: str, max_hops: int, min_wei: int) -> list[Cycle]:
    """Load-free entry point used by the tests."""
    adjacency = build_adjacency(snapshot, min_wei)
    start = find_start(snapshot, start_symbol)
    return canonical_order(enumerate_cycles(adjacency, start, max_hops))


def cycles_to_json(cycles: list[Cycle], snapshot: dict) -> list[dict]:
    """Output format shared with the C++ solver. "pools" are indices into
    snapshot["pools"]; "tokens" are addresses, starting and ending at S."""
    records = []
    for cycle in cycles:
        token_addresses = []
        for token in cycle.tokens:
            token_addresses.append(snapshot["tokens"][token]["address"])
        records.append({
            "pools": cycle.pools,
            "dirs": cycle.directions,
            "tokens": token_addresses,
            "sum_w": cycle.sum_w,
        })
    return records


def count_edges(adjacency: list[list[Edge]]) -> int:
    total = 0
    for edges in adjacency:
        total += len(edges)
    return total


def count_negative(cycles: list[Cycle]) -> int:
    negative = 0
    for cycle in cycles:
        if cycle.sum_w < 0:
            negative += 1
    return negative


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Brute-force cycle enumeration (reference).")
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--start", default="WETH")
    parser.add_argument("--k", type=int, default=3, help="maximum hops per cycle (>= 2)")
    parser.add_argument("--min-weth", default="1", help="minimum pool value in WETH")
    parser.add_argument("--out", type=Path, help="write cycles as JSON here")
    args = parser.parse_args(argv)
    if args.k < 2:
        parser.error("--k must be at least 2")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    snapshot = load_snapshot(args.snapshot)
    min_wei = weth_to_wei(args.min_weth)
    adjacency = build_adjacency(snapshot, min_wei)
    start = find_start(snapshot, args.start)

    # Timed: enumeration + canonical sort, the same span the C++ solver times.
    run_seconds: list[float] = []
    cycles: list[Cycle] = []
    for _ in range(TIMING_RUNS):
        run_start = time.perf_counter()
        cycles = canonical_order(enumerate_cycles(adjacency, start, args.k))
        run_seconds.append(time.perf_counter() - run_start)

    pools_kept = count_edges(adjacency) // 2
    print(f"pools: {pools_kept}")
    print(f"edges: {count_edges(adjacency)}")
    print(f"cycles: {len(cycles)}")
    print(f"negative cycles: {count_negative(cycles)}")
    print(f"runtime_ms (median of {TIMING_RUNS}): {statistics.median(run_seconds) * 1000:.3f}")

    if args.out is not None:
        with open(args.out, "w", encoding="utf-8", newline="\n") as file:
            json.dump(cycles_to_json(cycles, snapshot), file)
            file.write("\n")


if __name__ == "__main__":
    main()
