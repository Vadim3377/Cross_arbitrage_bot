"""Trade sizing: the composition and x* (sizing/compose.py), the exact V2
check, the V3 range check, gas arithmetic, and the injected-mispricing test:
move one deep pool's price by a known amount, rerun the pipeline, and check
the loop it creates against an independent hand calculation."""

import json
from decimal import Decimal, getcontext
from fractions import Fraction
from pathlib import Path

import pytest

from fetcher.v2math import get_amount_out
from sizing import exact_v2, funnel, gas, v3range
from sizing.compose import Hop, compose, hop_map, is_profitable, model_profit, optimal_input_floor

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "data" / "snapshot_26558577.json"
GAS_FILE = ROOT / "data" / "gas_26558577.json"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
V2_FEE_PIPS = 3000


def v2_hop(pool: int, reserve_in: int, reserve_out: int) -> Hop:
    return Hop(pool, 0, reserve_in, reserve_out, V2_FEE_PIPS, "v2")


# --- Composition and x* ---------------------------------------------------------

def test_one_hop_map_is_the_constant_product_formula():
    hop = v2_hop(0, 1_000_000, 2_000_000)
    f = hop_map(hop)
    x = 12_345
    expected = Fraction(997 * x * 2_000_000, 1000 * 1_000_000 + 997 * x)
    assert Fraction(f.a * x, f.b + f.c * x) == expected


def test_composed_map_equals_hop_by_hop_application():
    hops = [v2_hop(0, 10**21, 3 * 10**9), v2_hop(1, 5 * 10**9, 2 * 10**21), v2_hop(2, 7 * 10**20, 8 * 10**20)]
    x = 10**18
    amount = Fraction(x)
    for hop in hops:
        single = hop_map(hop)
        amount = Fraction(single.a * amount, single.b + single.c * amount)
    f = compose(hops)
    assert Fraction(f.a * x, f.b + f.c * x) == amount


def test_x_star_maximises_the_model_profit():
    hops = [v2_hop(0, 10**21, 3 * 10**12), v2_hop(1, 3 * 10**12, 11 * 10**20)]
    f = compose(hops)
    assert is_profitable(f)
    x = optimal_input_floor(f)
    best = model_profit(f, x)
    for other in (x - 1000, x - 1, x + 1, x + 2, x + 1000):
        assert model_profit(f, other) <= best + 1


def test_unprofitable_cycle_has_no_input():
    hops = [v2_hop(0, 10**21, 3 * 10**12), v2_hop(1, 3 * 10**12, 10**21)]
    f = compose(hops)
    assert not is_profitable(f)
    assert optimal_input_floor(f) == 0


def test_exact_v2_chain_matches_v2math():
    hops = [v2_hop(0, 10**21, 3 * 10**12), v2_hop(1, 3 * 10**12, 11 * 10**20)]
    x = 10**17
    assert exact_v2.chain_output(hops, x) == get_amount_out(get_amount_out(x, 10**21, 3 * 10**12),
                                                           3 * 10**12, 11 * 10**20)


def test_exact_v2_refuses_other_fees():
    with pytest.raises(ValueError):
        exact_v2.integer_optimum([Hop(0, 0, 10, 10, 500, "v2")], 5)


def test_signed_weth_format():
    assert funnel.weth(-5) == "-0.000000000000000005"
    assert funnel.weth(1500000000000000000) == "1.500000000000000000"


# --- V3 range check ---------------------------------------------------------------

def v3_pool(ticks: list[list[str]]) -> dict:
    """A V3 pool at tick 0 (sqrtP = 1) with virtual reserves 10^6 / 10^6."""
    return {"tick": 0, "sqrt_price_x96": str(2 ** 96), "ticks": ticks, "tick_range_covered": [-1000, 1000]}


def test_small_trade_stays_in_range_and_large_trade_leaves_it():
    pool = v3_pool([["-10", "5"], ["10", "-5"]])
    hop = Hop(0, 0, 10**6, 10**6, 0, "v3_virtual")
    assert v3range.hop_status(pool, hop, Fraction(10)) == "within_range"
    assert v3range.hop_status(pool, hop, Fraction(10**5)) == "exceeds_range"
    up = Hop(0, 1, 10**6, 10**6, 0, "v3_virtual")
    assert v3range.hop_status(pool, up, Fraction(10**5)) == "exceeds_range"


def test_no_ticks_on_one_side_falls_back_to_the_fetched_range():
    pool = v3_pool([["10", "-5"]])
    hop = Hop(0, 0, 10**6, 10**6, 0, "v3_virtual")
    assert v3range.hop_status(pool, hop, Fraction(10**4)) == "within_range"
    assert v3range.hop_status(pool, hop, Fraction(10**6)) == "beyond_tick_data"
    assert v3range.hop_status({"tick": 0}, hop, Fraction(1)) == "no_tick_data"


# --- Gas --------------------------------------------------------------------------

def test_gas_summary_and_cycle_cost():
    samples = {
        "v2": [{"gas_used": 100_000, "priority_fee": 2}, {"gas_used": 120_000, "priority_fee": 4}],
        "v3_virtual": [{"gas_used": 150_000, "priority_fee": 6}],
    }
    summary = gas.summarise(10, samples)
    assert summary["per_hop"]["v2"]["gas_per_hop"] == 110_000 - 21_000
    assert summary["per_hop"]["v3_virtual"]["gas_per_hop"] == 150_000 - 21_000
    assert summary["priority_fee_per_gas"] == 4
    units = gas.cycle_gas(summary, ["v2", "v3_virtual"])
    assert units == 21_000 + 89_000 + 129_000
    assert gas.gas_cost_wei(summary, ["v2", "v3_virtual"]) == units * 14


# --- Injected mispricing ------------------------------------------------------------

INJECTED_MOVE = Fraction(102, 100)   # the other token's reserve grows by 2%


def deep_v2_pair(snapshot: dict) -> tuple[int, int]:
    """(deepest, second) V2-style pools on the same WETH pair, both with at
    least 1 WETH of depth in both directions."""
    by_token: dict[str, list[tuple[Decimal, int]]] = {}
    for index, pool in enumerate(snapshot["pools"]):
        if pool["model"] != "v2" or WETH not in (pool["token0"], pool["token1"]):
            continue
        depth = min(Decimal(pool["depth_1pct_weth"][0]), Decimal(pool["depth_1pct_weth"][1]))
        if depth < 1:
            continue
        other = pool["token0"]
        if other == WETH:
            other = pool["token1"]
        by_token.setdefault(other, []).append((depth, index))
    pairs = []
    for pools in by_token.values():
        if len(pools) >= 2:
            pools.sort(reverse=True)
            pairs.append((pools[0][0], pools[0][1], pools[1][1]))
    pairs.sort(reverse=True)
    return pairs[0][1], pairs[0][2]


def weth_and_other(pool: dict) -> tuple[int, int]:
    """(WETH reserve, other token's reserve)."""
    if pool["token0"] == WETH:
        return int(pool["reserve0"]), int(pool["reserve1"])
    return int(pool["reserve1"]), int(pool["reserve0"])


def inject(snapshot: dict, pool_index: int) -> dict:
    """Copy of the snapshot with the pool's non-WETH reserve times 1.02:
    that token becomes 2% cheaper in this pool."""
    copy = json.loads(json.dumps(snapshot))
    pool = copy["pools"][pool_index]
    side = "reserve1"
    if pool["token1"] == WETH:
        side = "reserve0"
    pool[side] = str(int(pool[side]) * INJECTED_MOVE.numerator // INJECTED_MOVE.denominator)
    return copy


def hand_x_star_and_profit(r_in1: int, r_out1: int, r_in2: int, r_out2: int) -> tuple[Decimal, Decimal]:
    """Two V2 hops written out by hand, gamma = 997/1000:
        F(x) = g^2 Ro1 Ro2 x / (Ri1 Ri2 + (g Ri2 + g^2 Ro1) x)
        x*   = (sqrt(g^2 Ri1 Ro1 Ri2 Ro2) - Ri1 Ri2) / (g Ri2 + g^2 Ro1)
        P*   = F(x*) - x*
    computed in 80-digit decimals, independently of sizing/compose.py."""
    getcontext().prec = 80
    g = Decimal(997) / Decimal(1000)
    ri1, ro1, ri2, ro2 = Decimal(r_in1), Decimal(r_out1), Decimal(r_in2), Decimal(r_out2)
    x_star = ((g * g * ri1 * ro1 * ri2 * ro2).sqrt() - ri1 * ri2) / (g * ri2 + g * g * ro1)
    output = g * g * ro1 * ro2 * x_star / (ri1 * ri2 + (g * ri2 + g * g * ro1) * x_star)
    return x_star, output - x_star


@pytest.fixture(scope="module")
def injected():
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    deepest, second = deep_v2_pair(snapshot)
    return snapshot, deepest, second, inject(snapshot, deepest)


def loop_key(deepest: int, second: int, snapshot: dict) -> tuple:
    """(pools, dirs) of WETH -> other in the deepest pool, back in the second."""
    first_dir = 0
    if snapshot["pools"][deepest]["token1"] == WETH:
        first_dir = 1
    second_dir = 1
    if snapshot["pools"][second]["token1"] == WETH:
        second_dir = 0
    return (deepest, second), (first_dir, second_dir)


def find_record(records: list[dict], key: tuple) -> dict | None:
    for record in records:
        if (tuple(record["pools"]), tuple(record["dirs"])) == key:
            return record
    return None


def test_injected_loop_is_absent_before_injection(injected):
    snapshot, deepest, second, _ = injected
    cycles = funnel.solver_cycles(SNAPSHOT, "1", "30")
    assert find_record(cycles, loop_key(deepest, second, snapshot)) is None


def test_bot_finds_the_injected_loop_with_hand_calculated_size_and_profit(injected, tmp_path):
    snapshot, deepest, second, moved = injected
    path = tmp_path / "injected.json"
    path.write_text(json.dumps(moved), encoding="utf-8")
    cycles = funnel.solver_cycles(path, "1", "30")
    through = []
    for cycle in cycles:
        if deepest in cycle["pools"]:
            through.append(cycle)
    assert through, "no negative cycle through the injected pool"

    gas_info = json.loads(GAS_FILE.read_text(encoding="utf-8"))
    result = funnel.run_funnel(moved, through, gas_info, 100, exact=True)
    record = find_record(result["records"], loop_key(deepest, second, moved))
    assert record is not None, "the two-pool loop through the injected pool was not found"
    assert record["method"] == "v2_exact"

    weth1, other1 = weth_and_other(moved["pools"][deepest])
    weth2, other2 = weth_and_other(moved["pools"][second])
    x_star, profit = hand_x_star_and_profit(weth1, other1, other2, weth2)
    assert abs(Decimal(record["x_star_wei"]) - x_star) <= exact_v2.NEIGHBOURS + 1
    # Integer swaps round each hop down; the first hop's output loses under
    # one unit of the other token, worth under weth2 / other2 wei at the exit.
    rounding_bound = Decimal(weth2) / Decimal(other2) + 2
    assert 0 <= profit - record["gross_wei"] <= rounding_bound
    assert record["net_wei"] == record["gross_wei"] - record["gas_cost_wei"]
