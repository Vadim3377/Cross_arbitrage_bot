"""Simulated execution, the parts that need no RPC: the committed bytecode
matches the reviewed source, the executor's V3 price limits are TickMath's,
revert reasons decode verbatim, and hops are built in the right direction.
The on-chain results themselves are in data/validation_26558577.json."""

import re
from pathlib import Path

from eth_abi import encode
from eth_utils import keccak

from simulate import executor
from simulate import run as sim

ROOT = Path(__file__).resolve().parent.parent

# Uniswap V3 TickMath.getSqrtRatioAtTick multipliers, bits 1..19 of |tick|.
TICK_MULTIPLIERS = [
    0xfff97272373d413259a46990580e213a, 0xfff2e50f5f656932ef12357cf3c7fdcc, 0xffe5caca7e10e4e61c3624eaa0941cd0,
    0xffcb9843d60f6159c9db58835c926644, 0xff973b41fa98c081472e6896dfb254c0, 0xff2ea16466c96a3843ec78b326b52861,
    0xfe5dee046a99a2a811c461f1969c3053, 0xfcbe86c7900a88aedcffc83b479aa3a4, 0xf987a7253ac413176f2b074cf7815e54,
    0xf3392b0822b70005940c7a398e4b70f3, 0xe7159475a2c29b7443b29c7fa6e889d9, 0xd097f3bdfd2022b8845ad8f792aa5825,
    0xa9f746462d870fdf8a65dc1f90e061e5, 0x70d869a156d2a1b890bb3df62baf32f7, 0x31be135f97d08fd981231505542fcfa6,
    0x9aa508b5b7a84e1c677de54f3e99bc9, 0x5d6af8dedb81196699c329225ee604, 0x2216e584f5fa1ea926041bedfe98,
    0x48a170391f7dc42444e8fa2,
]


def sqrt_ratio_at_tick(tick: int) -> int:
    """Python port of TickMath.getSqrtRatioAtTick."""
    absolute = abs(tick)
    ratio = 1 << 128
    if absolute & 1:
        ratio = 0xfffcb933bd6fad37aa2d162d1a594001
    for bit, multiplier in enumerate(TICK_MULTIPLIERS):
        if absolute & (2 << bit):
            ratio = (ratio * multiplier) >> 128
    if tick > 0:
        ratio = (2 ** 256 - 1) // ratio
    rounded_up = 0
    if ratio % (1 << 32) != 0:
        rounded_up = 1
    return (ratio >> 32) + rounded_up


def constant(name: str) -> int:
    source = (ROOT / "simulate" / "CycleExecutor.sol").read_text(encoding="utf-8")
    return int(re.search(name + r" = (\d+);", source).group(1))


def test_artifact_matches_source():
    artifact = executor.load()          # raises if the source hash differs
    assert artifact["solc"] == executor.SOLC_VERSION
    assert len(artifact["bin_runtime"]) > 2


def test_price_limits_are_tickmath_bounds():
    assert constant("MIN_SQRT_RATIO_PLUS_1") == sqrt_ratio_at_tick(-887272) + 1
    assert constant("MAX_SQRT_RATIO_MINUS_1") == sqrt_ratio_at_tick(887272) - 1


def test_nested_revert_reason_is_decoded():
    inner = keccak(text="Error(string)")[:4] + encode(["string"], ["UniswapV2: TRANSFER_FAILED"])
    data = sim.HOP_FAILED + encode(["uint256", "bytes"], [2, inner])
    reason = sim.decode_reason(data)
    assert reason["hop"] == 2
    assert reason["inner"]["hex"] == "0x" + inner.hex()
    assert sim.innermost_text(reason) == "UniswapV2: TRANSFER_FAILED"
    assert sim.decode_reason(b"")["text"] == "(empty revert data)"


def test_revert_data_from_rpc_error():
    assert sim.revert_data({"data": "0x01ff"}) == b"\x01\xff"
    assert sim.revert_data({"data": {"data": "0x02"}}) == b"\x02"
    assert sim.revert_data({"message": "execution reverted"}) == b""


def test_calldata_gas():
    standard, floor = sim.calldata_gas(b"\x00\x00\x01")
    assert standard == 2 * 4 + 16
    assert floor == 21_000 + 10 * (2 + 4)


def test_weth_balance_slot_formula():
    owner = "0x582E3DA39948C6339433008703211aD2c13EB2ac"
    assert sim.balance_slot(owner) == "0x" + keccak(encode(["address", "uint256"], [owner, 3])).hex()


def test_hops_follow_direction():
    snapshot = {"pools": [
        {"address": "0xP0", "token0": "0xA", "token1": "0xB", "model": "v2"},
        {"address": "0xP1", "token0": "0xA", "token1": "0xB", "model": "v3_virtual"},
    ]}
    hops = sim.hops_for(snapshot, {"pools": [0, 1], "dirs": [0, 1]})
    assert hops == [("0xP0", "0xA", "0xB", True, False), ("0xP1", "0xB", "0xA", False, True)]
