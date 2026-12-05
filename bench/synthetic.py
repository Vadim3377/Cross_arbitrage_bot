"""Synthetic graphs larger than the real one, built from the real one.

Method (token cloning). Start from every real pool. Until the target pool
count is reached: pick a real token at random (seeded, uniformly, never the
start token), create a new token that copies it, and copy each of the real
token's pools with the new token in its place (same other token, same
reserves, same fee). The last clone stops as soon as the target is hit.

Why this matches the real distributions:
  - degree: every new token has a real token's degree, so non-start tokens
    follow the real degree distribution; tokens a clone pairs with (WETH
    above all) gain pools in proportion, as hubs do when new tokens list;
  - weights: every new pool is a real pool's reserves and fee, so its two
    edge weights are drawn from the real weight distribution, and every new
    cycle has the weight of a real cycle (the clone's price relative to its
    neighbours is the original token's).
What it does not model: tokens unlike any seen today. describe() records
quantiles of both distributions, real and synthetic, so the match can be
checked rather than taken on trust.
"""

import math
import random

# Fixed address prefixes mark synthetic tokens and pools in the files.
SYNTHETIC_TOKEN_PREFIX = "0x5e"
SYNTHETIC_POOL_PREFIX = "0x5f"
ADDRESS_HEX_DIGITS = 40
QUANTILES = [0.01, 0.1, 0.5, 0.9, 0.99]


def synthetic_address(prefix: str, index: int) -> str:
    digits = ADDRESS_HEX_DIGITS - (len(prefix) - 2)
    return prefix + format(index, "0" + str(digits) + "x")


def pools_by_token(pools: list[dict]) -> dict[str, list[dict]]:
    by_token: dict[str, list[dict]] = {}
    for pool in pools:
        by_token.setdefault(pool["token0"], []).append(pool)
        by_token.setdefault(pool["token1"], []).append(pool)
    return by_token


def clone_pool(pool: dict, original: str, clone: str, pool_index: int) -> dict:
    """The pool with the clone token in the original's place (same side,
    so reserve0/reserve1 still belong to token0/token1)."""
    copy = dict(pool)
    copy["address"] = synthetic_address(SYNTHETIC_POOL_PREFIX, pool_index)
    if pool["token0"] == original:
        copy["token0"] = clone
    else:
        copy["token1"] = clone
    return copy


def generate(snapshot: dict, target_pools: int, seed: int, start: str) -> dict:
    """A snapshot with exactly target_pools pools (see module docstring)."""
    pools = list(snapshot["pools"])
    tokens = list(snapshot["tokens"])
    if target_pools < len(pools):
        raise ValueError("target is below the real pool count; use a subset instead")
    by_token = pools_by_token(pools)
    token_entry = {}
    for token in tokens:
        token_entry[token["address"]] = token
    candidates = []
    for token in tokens:
        if token["address"].lower() != start.lower() and token["address"] in by_token:
            candidates.append(token["address"])

    rng = random.Random(seed)
    clone_count = 0
    while len(pools) < target_pools:
        original = rng.choice(candidates)
        clone = synthetic_address(SYNTHETIC_TOKEN_PREFIX, clone_count)
        clone_count += 1
        entry = dict(token_entry[original])
        entry["address"] = clone
        tokens.append(entry)
        for pool in by_token[original]:
            if len(pools) >= target_pools:
                break
            pools.append(clone_pool(pool, original, clone, len(pools)))

    synthetic = dict(snapshot)
    synthetic["tokens"] = tokens
    synthetic["pools"] = pools
    return synthetic


def edge_weights(pools: list[dict]) -> list[float]:
    """Both directions' w = -ln(gamma * R_out / R_in), as the solver computes."""
    weights = []
    for pool in pools:
        reserve0 = float(pool["reserve0"])
        reserve1 = float(pool["reserve1"])
        gamma = 1.0 - pool["fee_bps"] / 10000.0
        weights.append(-math.log(gamma * reserve1 / reserve0))
        weights.append(-math.log(gamma * reserve0 / reserve1))
    return weights


def quantiles(values: list[float]) -> dict[str, float]:
    """Nearest-rank quantiles of values, keyed "p1", "p10", ..."""
    ordered = sorted(values)
    result = {}
    for q in QUANTILES:
        rank = max(1, math.ceil(q * len(ordered)))
        result["p" + str(round(q * 100))] = ordered[rank - 1]
    return result


def degree_shares(degrees: list[int]) -> dict[str, float]:
    """Fraction of tokens with 1, 2, 3 and 4 or more pools. Most tokens have
    one pool, so the quantiles alone hide the shape of the tail."""
    counts = {"1": 0, "2": 0, "3": 0, "4+": 0}
    for degree in degrees:
        if degree >= 4:
            counts["4+"] += 1
        else:
            counts[str(degree)] += 1
    shares = {}
    for key, count in counts.items():
        shares[key] = count / len(degrees)
    return shares


def describe(snapshot: dict, start: str) -> dict:
    """Degree and weight distributions, for comparing real with synthetic."""
    by_token = pools_by_token(snapshot["pools"])
    start_degree = 0
    other_degrees = []
    for token, token_pools in by_token.items():
        if token.lower() == start.lower():
            start_degree = len(token_pools)
        else:
            other_degrees.append(len(token_pools))
    return {
        "pools": len(snapshot["pools"]),
        "tokens_with_pools": len(by_token),
        "start_degree": start_degree,
        "other_token_degree_mean": sum(other_degrees) / len(other_degrees),
        "other_token_degree_max": max(other_degrees),
        "other_token_degree_share": degree_shares(other_degrees),
        "other_token_degree_quantiles": quantiles(other_degrees),
        "edge_weight_quantiles": quantiles(edge_weights(snapshot["pools"])),
    }
