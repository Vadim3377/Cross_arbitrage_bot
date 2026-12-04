"""Uniswap V2-style pool discovery (Uniswap V2 and SushiSwap).

Both DEXes use the same factory and pair contracts, so one code path serves
both; only the factory address differs.
"""

from fetcher import abi
from fetcher.config import MODEL_V2, V2_FACTORIES, V2_FEE_BPS, ZERO_ADDRESS
from fetcher.models import PairRef, Pool, Token, checked_token1
from fetcher.multicall import Call, MulticallClient


def verify_v2_factories(client: MulticallClient) -> dict[str, int]:
    """Confirm each factory address is a live V2 factory (allPairsLength > 0)."""
    names = list(V2_FACTORIES.keys())
    calls: list[Call] = []
    for name in names:
        data = abi.encode_call(abi.FACTORY_ALL_PAIRS_LENGTH, [], [])
        calls.append(Call(V2_FACTORIES[name], data))
    results = client.run(calls)

    lengths: dict[str, int] = {}
    for name, result in zip(names, results):
        if not result.success or len(result.data) == 0:
            raise RuntimeError(f"{name}: allPairsLength() failed at {V2_FACTORIES[name]}")
        length = abi.decode_uint(result.data)
        if length == 0:
            raise RuntimeError(f"{name}: allPairsLength() is 0 at {V2_FACTORIES[name]}")
        lengths[name] = length
    return lengths


def find_v2_pairs(client: MulticallClient, tokens: list[Token]) -> tuple[list[PairRef], int]:
    """getPair for every unordered token pair on every V2 factory.

    Returns the existing pairs and the number of getPair calls made.
    """
    candidates: list[tuple[str, str, str]] = []
    for i in range(len(tokens)):
        for j in range(i + 1, len(tokens)):
            for dex in V2_FACTORIES:
                candidates.append((dex, tokens[i].address, tokens[j].address))

    calls: list[Call] = []
    for dex, token_a, token_b in candidates:
        data = abi.encode_call(abi.FACTORY_GET_PAIR, ["address", "address"], [token_a, token_b])
        calls.append(Call(V2_FACTORIES[dex], data))
    results = client.run(calls)

    pairs: list[PairRef] = []
    for (dex, token_a, token_b), result in zip(candidates, results):
        if not result.success:
            raise RuntimeError(f"{dex}: getPair({token_a}, {token_b}) failed")
        pair_address = abi.decode_address(result.data)
        if pair_address == ZERO_ADDRESS:
            continue
        pairs.append(PairRef(
            address=pair_address,
            dex=dex,
            token_a=token_a,
            token_b=token_b,
            fee_bps=V2_FEE_BPS,
        ))
    return pairs, len(calls)


def fetch_v2_pools(client: MulticallClient, pairs: list[PairRef]) -> list[Pool]:
    """Read token0 and reserves for every existing V2 pair.

    A V2 pair's reserves are the tokens it holds (as of its last sync), so
    they double as the balances used by the liquidity filter. That saves two
    balanceOf calls per pair.
    """
    calls: list[Call] = []
    for pair in pairs:
        calls.append(Call(pair.address, abi.encode_call(abi.PAIR_TOKEN0, [], [])))
        calls.append(Call(pair.address, abi.encode_call(abi.PAIR_GET_RESERVES, [], [])))
    results = client.run(calls)

    pools: list[Pool] = []
    for index, pair in enumerate(pairs):
        token0_result = results[2 * index]
        reserves_result = results[2 * index + 1]
        if not token0_result.success or not reserves_result.success:
            raise RuntimeError(f"{pair.dex}: reading pair {pair.address} failed")

        token0 = abi.decode_address(token0_result.data)
        token1 = checked_token1(pair.address, token0, pair.token_a, pair.token_b)
        reserve0, reserve1 = abi.decode_reserves(reserves_result.data)
        pools.append(Pool(
            address=pair.address,
            dex=pair.dex,
            model=MODEL_V2,
            token0=token0,
            token1=token1,
            reserve0=reserve0,
            reserve1=reserve1,
            balance0=reserve0,
            balance1=reserve1,
            fee_bps=pair.fee_bps,
        ))
    return pools
