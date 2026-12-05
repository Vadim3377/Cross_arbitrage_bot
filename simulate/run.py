"""Simulated execution of a cycle: one eth_call with a state override.

The executor (simulate/CycleExecutor.sol) is not deployed. Each simulation
is a single eth_call at a pinned block whose state override
  - puts the executor's runtime code at EXECUTOR (an address with no code
    or balance of its own: the last 20 bytes of keccak("CycleExecutor")),
  - sets WETH9's balanceOf[EXECUTOR] to the input, by writing the mapping's
    storage slot keccak(abi.encode(EXECUTOR, WETH_BALANCE_SLOT)).
WETH_BALANCE_SLOT = 3 is WETH9's layout (name, symbol, decimals, balanceOf);
check_weth_slot() verifies it on a real holder before anything relies on it.

The call returns the final WETH balance, each hop's output and gas (measured
inside the contract), or reverts with HopFailed(hop, reason), whose reason
is kept verbatim (hex) and decoded where it is a standard Error(string) or
Panic(uint256).
"""

from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

from simulate import executor

WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
WETH_BALANCE_SLOT = 3
EXECUTOR = to_checksum_address(keccak(text="CycleExecutor")[12:])
# A sender with no code, so the call looks like a plain transaction.
SENDER = to_checksum_address(keccak(text="CycleExecutor sender")[12:])
GAS_LIMIT = 30_000_000
HOP_TYPE = "(address,address,address,bool,bool)[]"
RUN_SIGNATURE = f"run({HOP_TYPE},uint256)"
RUN_OUTPUT = ["uint256", "uint256[]", "uint256[]", "uint256"]
HOP_FAILED = keccak(text="HopFailed(uint256,bytes)")[:4]
ERROR_STRING = keccak(text="Error(string)")[:4]
PANIC = keccak(text="Panic(uint256)")[:4]
INTRINSIC_GAS = 21_000
# EIP-2028 calldata prices, and the EIP-7623 floor (10 gas per token,
# a token being a zero byte or a quarter of a non-zero byte).
CALLDATA_ZERO_GAS = 4
CALLDATA_NONZERO_GAS = 16
CALLDATA_FLOOR_PER_TOKEN = 10
NONZERO_TOKENS = 4


class RequestBudgetExceeded(RuntimeError):
    pass


class CountingRpc:
    """Sends raw JSON-RPC requests through a web3 provider and counts them,
    in total and per method. With max_requests set, a request that would go
    past it raises RequestBudgetExceeded instead of being sent."""

    def __init__(self, w3, max_requests: int | None = None) -> None:
        self.w3 = w3
        self.requests = 0
        self.by_method: dict[str, int] = {}
        self.max_requests = max_requests

    def request(self, method: str, params: list) -> dict:
        if self.max_requests is not None and self.requests >= self.max_requests:
            raise RequestBudgetExceeded(f"request budget of {self.max_requests} reached before {method}")
        self.requests += 1
        self.by_method[method] = self.by_method.get(method, 0) + 1
        return self.w3.provider.make_request(method, params)


def balance_slot(owner: str) -> str:
    return "0x" + keccak(encode(["address", "uint256"], [owner, WETH_BALANCE_SLOT])).hex()


def block_param(block: int) -> str:
    return hex(block)


def check_weth_slot(rpc: CountingRpc, block: int, holder: str) -> int:
    """balanceOf(holder) must equal the storage at the computed slot."""
    data = "0x70a08231" + encode(["address"], [holder]).hex()
    called = rpc.request("eth_call", [{"to": WETH, "data": data}, block_param(block)])
    stored = rpc.request("eth_getStorageAt", [WETH, balance_slot(holder), block_param(block)])
    balance = int(called["result"], 16)
    if balance != int(stored["result"], 16) or balance == 0:
        raise RuntimeError("WETH9 balanceOf slot check failed: the storage override would be wrong")
    return balance


def hops_for(snapshot: dict, cycle: dict) -> list[tuple]:
    """(pool, tokenIn, tokenOut, zeroForOne, isV3) per hop."""
    hops = []
    for pool_index, direction in zip(cycle["pools"], cycle["dirs"]):
        pool = snapshot["pools"][pool_index]
        token_in = pool["token0"]
        token_out = pool["token1"]
        if direction == 1:
            token_in = pool["token1"]
            token_out = pool["token0"]
        hops.append((pool["address"], token_in, token_out, direction == 0, pool["model"] != "v2"))
    return hops


def calldata(hops: list[tuple], amount_in: int) -> bytes:
    return keccak(text=RUN_SIGNATURE)[:4] + encode([HOP_TYPE, "uint256"], [hops, amount_in])


def calldata_gas(data: bytes) -> tuple[int, int]:
    """(standard calldata gas, EIP-7623 floor including intrinsic gas)."""
    zeros = data.count(0)
    nonzeros = len(data) - zeros
    standard = zeros * CALLDATA_ZERO_GAS + nonzeros * CALLDATA_NONZERO_GAS
    floor = INTRINSIC_GAS + CALLDATA_FLOOR_PER_TOKEN * (zeros + NONZERO_TOKENS * nonzeros)
    return standard, floor


def decode_reason(data: bytes) -> dict:
    """Revert data, verbatim and decoded where the format is known."""
    result = {"hex": "0x" + data.hex()}
    if len(data) == 0:
        result["text"] = "(empty revert data)"
    elif data[:4] == HOP_FAILED:
        hop, inner = decode(["uint256", "bytes"], data[4:])
        result["hop"] = hop
        result["inner"] = decode_reason(inner)
    elif data[:4] == ERROR_STRING:
        result["text"] = decode(["string"], data[4:])[0]
    elif data[:4] == PANIC:
        result["text"] = f"Panic({decode(['uint256'], data[4:])[0]})"
    else:
        result["text"] = "(unrecognised revert data)"
    return result


def innermost_text(reason: dict) -> str:
    while "inner" in reason:
        reason = reason["inner"]
    return reason.get("text", reason["hex"])


def revert_data(error: dict) -> bytes:
    """The revert bytes from a JSON-RPC error (providers put them in data)."""
    data = error.get("data")
    if isinstance(data, dict):
        data = data.get("data")
    if not isinstance(data, str):
        return b""
    return bytes.fromhex(data.removeprefix("0x"))


def simulate(rpc: CountingRpc, block: int, hops: list[tuple], amount_in: int) -> dict:
    """Execute the hops once, starting with amount_in WETH, at `block`."""
    code = executor.load()["bin_runtime"]
    data = calldata(hops, amount_in)
    overrides = {
        EXECUTOR: {"code": code},
        WETH: {"stateDiff": {balance_slot(EXECUTOR): "0x" + amount_in.to_bytes(32, "big").hex()}},
    }
    transaction = {"from": SENDER, "to": EXECUTOR, "data": "0x" + data.hex(), "gas": hex(GAS_LIMIT)}
    response = rpc.request("eth_call", [transaction, block_param(block), overrides])
    standard, floor = calldata_gas(data)
    result = {"amount_in": amount_in, "calldata_gas": standard, "eip7623_floor_gas": floor}
    if "error" in response:
        error = response["error"]
        reason = decode_reason(revert_data(error))
        result.update({"ok": False, "rpc_error": error.get("message", ""), "revert": reason,
                       "revert_text": innermost_text(reason), "failed_hop": reason.get("hop")})
        return result
    final_balance, hop_out, hop_gas, total_gas = decode(RUN_OUTPUT, bytes.fromhex(response["result"][2:]))
    transaction_gas = max(INTRINSIC_GAS + standard + total_gas, floor)
    result.update({"ok": True, "final_balance": final_balance, "hop_out": list(hop_out),
                   "hop_gas": list(hop_gas), "execution_gas": total_gas, "transaction_gas": transaction_gas})
    return result
