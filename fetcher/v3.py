"""Uniswap V3 pools: discovery, state and tick data."""

import logging

from fetcher import abi
from fetcher.config import (
    MODEL_V3_VIRTUAL,
    PIPS_PER_BPS,
    V3_CHECK_FEE,
    V3_CHECK_TICK_SPACING,
    V3_DEX_NAME,
    V3_FACTORY,
    V3_FEE_TIERS,
    ZERO_ADDRESS,
)
from fetcher.models import PairRef, Pool, Token, sorted_pair
from fetcher.multicall import Call, MulticallClient
from fetcher.v3math import (
    covered_tick_range,
    initialized_ticks_in_word,
    virtual_reserves,
    words_around,
)

logger = logging.getLogger(__name__)

STATE_CALLS_PER_POOL = 5
INT16_MIN = -(2**15)
INT16_MAX = 2**15 - 1


def verify_v3_factory(client: MulticallClient) -> None:
    """Prove the V3 factory address is genuine by checking a known setting.

    The real factory maps the 0.3% fee tier to tick spacing 60. Any other
    contract (or an empty address) will not return that.
    """
    data = abi.encode_call(abi.V3_FACTORY_FEE_AMOUNT_TICK_SPACING, ["uint24"], [V3_CHECK_FEE])
    result = client.run([Call(V3_FACTORY, data)])[0]
    if not result.success or len(result.data) == 0:
        raise RuntimeError(f"{V3_DEX_NAME}: feeAmountTickSpacing() failed at {V3_FACTORY}")
    spacing = abi.decode_int(result.data)
    if spacing != V3_CHECK_TICK_SPACING:
        raise RuntimeError(
            f"{V3_DEX_NAME}: feeAmountTickSpacing({V3_CHECK_FEE}) is {spacing}, "
            f"expected {V3_CHECK_TICK_SPACING}"
        )


def v3_refs_from_logs(logs: list[dict]) -> list[PairRef]:
    """Turn PoolCreated logs into pools. The fee (in pips) is the third topic.

    V3 has no on-chain pool count to cross-check against, so the count of
    logs is reported in the meta file instead.
    """
    refs: list[PairRef] = []
    for log in logs:
        topics = log["topics"]
        token0 = abi.address_from_topic(bytes.fromhex(topics[1][2:]))
        token1 = abi.address_from_topic(bytes.fromhex(topics[2][2:]))
        fee_pips = int(topics[3], 16)
        _tick_spacing, pool = abi.decode_pool_created_data(bytes.fromhex(log["data"][2:]))
        refs.append(PairRef(
            address=pool,
            dex=V3_DEX_NAME,
            token0=token0,
            token1=token1,
            fee_bps=fee_pips // PIPS_PER_BPS,
        ))
    return refs


def find_v3_pools(client: MulticallClient, tokens: list[Token]) -> tuple[list[PairRef], int]:
    """Whitelist mode: getPool for every unordered token pair and fee tier.

    Returns the existing pools and the number of getPool calls made.
    """
    candidates: list[tuple[str, str, int]] = []
    for i in range(len(tokens)):
        for j in range(i + 1, len(tokens)):
            for fee in V3_FEE_TIERS:
                candidates.append((tokens[i].address, tokens[j].address, fee))

    calls: list[Call] = []
    for token_a, token_b, fee in candidates:
        data = abi.encode_call(
            abi.V3_FACTORY_GET_POOL, ["address", "address", "uint24"], [token_a, token_b, fee]
        )
        calls.append(Call(V3_FACTORY, data))
    results = client.run(calls)

    pools: list[PairRef] = []
    for (token_a, token_b, fee), result in zip(candidates, results):
        if not result.success:
            raise RuntimeError(f"{V3_DEX_NAME}: getPool({token_a}, {token_b}, {fee}) failed")
        pool_address = abi.decode_address(result.data)
        if pool_address == ZERO_ADDRESS:
            continue
        token0, token1 = sorted_pair(token_a, token_b)
        pools.append(PairRef(
            address=pool_address,
            dex=V3_DEX_NAME,
            token0=token0,
            token1=token1,
            fee_bps=fee // PIPS_PER_BPS,
        ))
    return pools, len(calls)


def fetch_liquidity(client: MulticallClient, refs: list[PairRef]) -> tuple[list[tuple[PairRef, int]], dict[str, int]]:
    """Step 1: liquidity() for every pool.

    Most V3 pools have no liquidity at the current price. Checking that first
    with one call per pool avoids five more calls for each of them.
    """
    calls: list[Call] = []
    for ref in refs:
        calls.append(Call(ref.address, abi.encode_call(abi.V3_POOL_LIQUIDITY, [], [])))
    results = client.run(calls)

    live: list[tuple[PairRef, int]] = []
    dropped = {"liquidity() failed": 0, "zero liquidity": 0}
    for ref, result in zip(refs, results):
        if not result.success or len(result.data) == 0:
            dropped["liquidity() failed"] += 1
            continue
        liquidity = abi.decode_uint(result.data)
        if liquidity == 0:
            dropped["zero liquidity"] += 1
            continue
        live.append((ref, liquidity))
    return live, dropped


def state_calls(ref: PairRef) -> list[Call]:
    """Step 2: the five calls that complete one pool's state, in a fixed order."""
    return [
        Call(ref.address, abi.encode_call(abi.V3_POOL_SLOT0, [], [])),
        Call(ref.address, abi.encode_call(abi.V3_POOL_FEE, [], [])),
        Call(ref.address, abi.encode_call(abi.V3_POOL_TICK_SPACING, [], [])),
        Call(ref.token0, abi.encode_call(abi.ERC20_BALANCE_OF, ["address"], [ref.address])),
        Call(ref.token1, abi.encode_call(abi.ERC20_BALANCE_OF, ["address"], [ref.address])),
    ]


def fetch_v3_pools(client: MulticallClient, refs: list[PairRef]) -> tuple[list[Pool], dict[str, int]]:
    """Read state for every V3 pool and convert it to virtual reserves.

    Pools with zero in-range liquidity are dropped: a trade there would
    immediately leave the current tick, so virtual reserves say nothing
    useful. Returns the pools kept and counts of drops by reason.
    """
    live, dropped = fetch_liquidity(client, refs)
    dropped["state call failed"] = 0
    dropped["fee mismatch"] = 0

    calls: list[Call] = []
    for ref, _liquidity in live:
        calls.extend(state_calls(ref))
    results = client.run(calls)

    pools: list[Pool] = []
    for index, (ref, liquidity) in enumerate(live):
        first = STATE_CALLS_PER_POOL * index
        pool_results = results[first:first + STATE_CALLS_PER_POOL]
        failed = False
        for result in pool_results:
            if not result.success or len(result.data) == 0:
                failed = True
        if failed:
            dropped["state call failed"] += 1
            continue

        sqrt_price_x96, tick = abi.decode_slot0(pool_results[0].data)
        fee_pips = abi.decode_uint(pool_results[1].data)
        tick_spacing = abi.decode_int(pool_results[2].data)
        balance0 = abi.decode_uint(pool_results[3].data)
        balance1 = abi.decode_uint(pool_results[4].data)

        if fee_pips != ref.fee_bps * PIPS_PER_BPS:
            dropped["fee mismatch"] += 1
            continue
        if sqrt_price_x96 == 0:
            dropped["state call failed"] += 1
            continue

        reserve0, reserve1 = virtual_reserves(liquidity, sqrt_price_x96)
        pools.append(Pool(
            address=ref.address,
            dex=V3_DEX_NAME,
            model=MODEL_V3_VIRTUAL,
            token0=ref.token0,
            token1=ref.token1,
            reserve0=reserve0,
            reserve1=reserve1,
            balance0=balance0,
            balance1=balance1,
            fee_bps=ref.fee_bps,
            sqrt_price_x96=sqrt_price_x96,
            liquidity=liquidity,
            tick=tick,
            tick_spacing=tick_spacing,
        ))
    logger.info("V3 pools with state: %d, dropped %s", len(pools), dropped)
    return pools, dropped


def valid_words(words: list[int]) -> list[int]:
    """tickBitmap takes an int16; words outside it cannot exist."""
    kept = []
    for word in words:
        if INT16_MIN <= word <= INT16_MAX:
            kept.append(word)
    return kept


def fetch_tick_data(client: MulticallClient, pools: list[Pool], words_each_side: int) -> dict[str, int]:
    """Initialized ticks near the current price, for each given V3 pool.

    Two rounds of calls: tickBitmap for the words around the current tick
    tells which ticks are initialized; ticks(t) for each of those gives
    liquidityNet, the change in active liquidity when the price crosses t.
    Sets pool.ticks and pool.tick_range. A pool whose data cannot be read
    keeps ticks = None and is later treated as "in-range only".
    """
    word_calls: list[Call] = []
    word_owners: list[tuple[Pool, int]] = []
    for pool in pools:
        for word in valid_words(words_around(pool.tick, pool.tick_spacing, words_each_side)):
            word_calls.append(Call(pool.address, abi.encode_call(abi.V3_POOL_TICK_BITMAP, ["int16"], [word])))
            word_owners.append((pool, word))
    word_results = client.run(word_calls)

    candidates: dict[str, list[int]] = {}
    words_read: dict[str, list[int]] = {}
    failed_pools: set[str] = set()
    for (pool, word), result in zip(word_owners, word_results):
        if not result.success or len(result.data) == 0:
            failed_pools.add(pool.address)
            continue
        bitmap = abi.decode_uint(result.data)
        candidates.setdefault(pool.address, []).extend(
            initialized_ticks_in_word(word, bitmap, pool.tick_spacing)
        )
        words_read.setdefault(pool.address, []).append(word)

    tick_calls: list[Call] = []
    tick_owners: list[tuple[str, int]] = []
    for address, ticks in candidates.items():
        if address in failed_pools:
            continue
        for tick in ticks:
            tick_calls.append(Call(address, abi.encode_call(abi.V3_POOL_TICKS, ["int24"], [tick])))
            tick_owners.append((address, tick))
    tick_results = client.run(tick_calls)

    net_by_pool: dict[str, list[tuple[int, int]]] = {}
    for (address, tick), result in zip(tick_owners, tick_results):
        if not result.success or len(result.data) == 0:
            failed_pools.add(address)
            continue
        gross, net = abi.decode_tick_info(result.data)
        if gross > 0:
            net_by_pool.setdefault(address, []).append((tick, net))

    stats = {"pools_requested": len(pools), "pools_with_tick_data": 0, "pools_failed": 0, "initialized_ticks": 0}
    for pool in pools:
        if pool.address in failed_pools or pool.address not in words_read:
            stats["pools_failed"] += 1
            continue
        ticks = sorted(net_by_pool.get(pool.address, []))
        pool.ticks = ticks
        pool.tick_range = covered_tick_range(words_read[pool.address], pool.tick_spacing)
        stats["pools_with_tick_data"] += 1
        stats["initialized_ticks"] += len(ticks)
    logger.info("tick data: %s", stats)
    return stats
