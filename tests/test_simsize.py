"""Golden-section search of validate/simsize.py, on known functions (no RPC)."""

import math

from validate import simsize


class KnownObjective(simsize.Objective):
    """net(x) from a Python function; None means the simulation reverted."""

    def __init__(self, function) -> None:
        super().__init__(rpc=None, block=0, hops=[], gas_price=0)
        self.function = function

    def __call__(self, amount_in: int) -> float:
        if amount_in not in self.points:
            value = None
            if amount_in > 0:
                value = self.function(amount_in)
            point = {"amount_in_wei": amount_in, "ok": value is not None}
            if value is not None:
                point["net_wei"] = value
            self.points[amount_in] = point
        point = self.points[amount_in]
        if not point["ok"]:
            return -math.inf
        return point["net_wei"]


X_STAR = 10 ** 18


def test_finds_the_maximum_of_a_concave_function():
    peak = 1_234_000_000_000_000_000
    objective = KnownObjective(lambda x: -((x - peak) ** 2) // 10 ** 18)
    search = simsize.golden_section(objective, X_STAR)
    best = objective.best()
    assert search["converged"]
    assert abs(best["amount_in_wei"] - peak) <= simsize.REL_TOL * peak
    assert objective.simulations() <= simsize.MAX_SIMULATIONS


def test_profit_up_to_a_revert_cliff():
    """Increasing profit until the input is too large and the call reverts:
    the search ends just below the cliff."""
    cliff = 1_100_000_000_000_000_000
    objective = KnownObjective(lambda x: None if x > cliff else x)
    simsize.golden_section(objective, X_STAR)
    best = objective.best()
    assert cliff * (1 - simsize.REL_TOL) <= best["amount_in_wei"] <= cliff


def test_stops_at_the_simulation_cap():
    objective = KnownObjective(lambda x: -((x - X_STAR // 3) ** 2) // 10 ** 18)
    original = simsize.MAX_SIMULATIONS
    simsize.MAX_SIMULATIONS = 8
    try:
        search = simsize.golden_section(objective, X_STAR)
    finally:
        simsize.MAX_SIMULATIONS = original
    assert not search["converged"]
    assert objective.simulations() == 8


def test_everything_reverts():
    objective = KnownObjective(lambda x: None)
    simsize.golden_section(objective, X_STAR)
    assert objective.best() is None
