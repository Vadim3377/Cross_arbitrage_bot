"""Uniswap V3 pool discovery.

Same whitelist x factory method as V2, but V3 has one pool per fee tier, so
every token pair is looked up once per tier.
"""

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
from fetcher.models import PairRef, Pool, Token, checked_token1
from fetcher.multicall import Call, MulticallClient
from fetcher.v3math import virtual_reserves

logger = logging.getLogger(__name__)

CALLS_PER_V3_POOL = 6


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


def find_v3_pools(client: MulticallClient, tokens: list[Token]) -> tuple[list[PairRef], int]:
    """getPool for every unordered token pair and every fee tier.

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
        pools.append(PairRef(
            address=pool_address,
            dex=V3_DEX_NAME,
            token_a=token_a,
            token_b=token_b,
            fee_bps=fee // PIPS_PER_BPS,
        ))
    return pools, len(calls)


def v3_state_calls(pool: PairRef) -> list[Call]:
    """The six calls that describe one V3 pool, in a fixed order.

    The pool's tokens are sorted by address, so we know token0/token1 before
    asking and can request both balances in the same batch.
    """
    token0 = pool.token_a
    token1 = pool.token_b
    if int(token1, 16) < int(token0, 16):
        token0 = pool.token_b
        token1 = pool.token_a
    return [
        Call(pool.address, abi.encode_call(abi.PAIR_TOKEN0, [], [])),
        Call(pool.address, abi.encode_call(abi.V3_POOL_SLOT0, [], [])),
        Call(pool.address, abi.encode_call(abi.V3_POOL_LIQUIDITY, [], [])),
        Call(pool.address, abi.encode_call(abi.V3_POOL_FEE, [], [])),
        Call(token0, abi.encode_call(abi.ERC20_BALANCE_OF, ["address"], [pool.address])),
        Call(token1, abi.encode_call(abi.ERC20_BALANCE_OF, ["address"], [pool.address])),
    ]


def fetch_v3_pools(client: MulticallClient, refs: list[PairRef]) -> tuple[list[Pool], int]:
    """Read state for every V3 pool and convert it to virtual reserves.

    Pools with zero in-range liquidity are dropped: a trade there would
    immediately leave the current tick, so virtual reserves say nothing
    useful. Returns the pools kept and how many were dropped for this.
    """
    calls: list[Call] = []
    for ref in refs:
        calls.extend(v3_state_calls(ref))
    results = client.run(calls)

    pools: list[Pool] = []
    zero_liquidity = 0
    for index, ref in enumerate(refs):
        first = CALLS_PER_V3_POOL * index
        pool_results = results[first:first + CALLS_PER_V3_POOL]
        for result in pool_results:
            if not result.success or len(result.data) == 0:
                raise RuntimeError(f"{V3_DEX_NAME}: reading pool {ref.address} failed")

        token0 = abi.decode_address(pool_results[0].data)
        token1 = checked_token1(ref.address, token0, ref.token_a, ref.token_b)
        sqrt_price_x96, tick = abi.decode_slot0(pool_results[1].data)
        liquidity = abi.decode_uint(pool_results[2].data)
        fee_pips = abi.decode_uint(pool_results[3].data)
        balance0 = abi.decode_uint(pool_results[4].data)
        balance1 = abi.decode_uint(pool_results[5].data)

        if fee_pips != ref.fee_bps * PIPS_PER_BPS:
            raise RuntimeError(f"{ref.address}: fee() is {fee_pips}, factory said {ref.fee_bps} bps")
        if liquidity == 0:
            zero_liquidity += 1
            continue

        reserve0, reserve1 = virtual_reserves(liquidity, sqrt_price_x96)
        pools.append(Pool(
            address=ref.address,
            dex=V3_DEX_NAME,
            model=MODEL_V3_VIRTUAL,
            token0=token0,
            token1=token1,
            reserve0=reserve0,
            reserve1=reserve1,
            balance0=balance0,
            balance1=balance1,
            fee_bps=ref.fee_bps,
            sqrt_price_x96=sqrt_price_x96,
            liquidity=liquidity,
            tick=tick,
        ))
    logger.info("dropped %d V3 pools with zero in-range liquidity", zero_liquidity)
    return pools, zero_liquidity
