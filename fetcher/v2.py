"""Uniswap V2-style pools (Uniswap V2 and SushiSwap).

Both DEXes use the same factory and pair contracts, so one code path serves
both; only the factory address differs.
"""

import logging

from fetcher import abi
from fetcher.config import MODEL_V2, V2_FACTORIES, V2_FEE_BPS, ZERO_ADDRESS
from fetcher.models import PairRef, Pool, Token, sorted_pair
from fetcher.multicall import Call, MulticallClient

logger = logging.getLogger(__name__)


def verify_v2_factories(client: MulticallClient) -> dict[str, int]:
    """Confirm each factory address is a live V2 factory (allPairsLength > 0).

    The lengths are also the integrity check for log-based discovery: the
    number of PairCreated events must equal allPairsLength at the same block.
    """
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


def v2_refs_from_logs(dex: str, logs: list[dict], all_pairs_length: int) -> list[PairRef]:
    """Turn PairCreated logs into pairs, checking none is missing or extra.

    Each PairCreated carries allPairsLength right after that pair was made,
    i.e. its 1-based index. A complete scan sees every index 1..N exactly
    once, where N is allPairsLength at the pinned block. Anything else means
    a chunk was lost or duplicated, so we stop.
    """
    refs: list[PairRef] = []
    indices: set[int] = set()
    for log in logs:
        topics = log["topics"]
        token0 = abi.address_from_topic(bytes.fromhex(topics[1][2:]))
        token1 = abi.address_from_topic(bytes.fromhex(topics[2][2:]))
        pair, index = abi.decode_pair_created_data(bytes.fromhex(log["data"][2:]))
        indices.add(index)
        refs.append(PairRef(address=pair, dex=dex, token0=token0, token1=token1, fee_bps=V2_FEE_BPS))

    if len(logs) != all_pairs_length:
        raise RuntimeError(
            f"{dex}: found {len(logs)} PairCreated logs but allPairsLength() is {all_pairs_length}"
        )
    if indices != set(range(1, all_pairs_length + 1)):
        raise RuntimeError(f"{dex}: PairCreated indices are not exactly 1..{all_pairs_length}")
    return refs


def find_v2_pairs(client: MulticallClient, tokens: list[Token]) -> tuple[list[PairRef], int]:
    """Whitelist mode: getPair for every unordered token pair on every factory.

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
        token0, token1 = sorted_pair(token_a, token_b)
        pairs.append(PairRef(address=pair_address, dex=dex, token0=token0, token1=token1, fee_bps=V2_FEE_BPS))
    return pairs, len(calls)


def fetch_v2_pools(client: MulticallClient, refs: list[PairRef]) -> tuple[list[Pool], dict[str, int]]:
    """getReserves for every pair; drop pairs that fail or are empty.

    A V2 pair's reserves are the tokens it holds (as of its last sync), so
    they double as the balances used for valuation. Returns the pools and
    counts of drops by reason.
    """
    calls: list[Call] = []
    for ref in refs:
        calls.append(Call(ref.address, abi.encode_call(abi.PAIR_GET_RESERVES, [], [])))
    results = client.run(calls)

    pools: list[Pool] = []
    dropped = {"getReserves failed": 0, "empty reserves": 0}
    for ref, result in zip(refs, results):
        if not result.success or len(result.data) == 0:
            dropped["getReserves failed"] += 1
            continue
        reserve0, reserve1 = abi.decode_reserves(result.data)
        if reserve0 == 0 or reserve1 == 0:
            dropped["empty reserves"] += 1
            continue
        pools.append(Pool(
            address=ref.address,
            dex=ref.dex,
            model=MODEL_V2,
            token0=ref.token0,
            token1=ref.token1,
            reserve0=reserve0,
            reserve1=reserve1,
            balance0=reserve0,
            balance1=reserve1,
            fee_bps=ref.fee_bps,
        ))
    logger.info("V2 pools with state: %d, dropped %s", len(pools), dropped)
    return pools, dropped
