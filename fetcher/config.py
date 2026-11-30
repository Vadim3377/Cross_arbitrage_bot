"""Static configuration for pool discovery.

Kept in one module so every address and threshold the fetcher relies on can be
reviewed in one place. Addresses are verified on-chain at runtime, not trusted.
"""

CHAIN_ID: int = 1

MULTICALL3_ADDRESS: str = "0xcA11bde05977b3631167028862bE2a173976CA11"

FACTORIES: dict[str, str] = {
    "uniswap_v2": "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f",
    "sushiswap": "0xC0AEe478e3658e2610c5F7A4A2E1777cE9e4f2Ac",
}

V2_FEE_BPS: int = 30

# TODO (Phase 1): ~40 liquid mainnet ERC-20s as {symbol: address}.
TOKEN_WHITELIST: dict[str, str] = {}

# Pin the snapshot a couple of blocks behind head to avoid reorged blocks.
BLOCK_OFFSET_FROM_LATEST: int = 2

MIN_LIQUIDITY_WETH: int = 10

MULTICALL_BATCH_SIZE: int = 500
MAX_BATCH_RETRIES: int = 3
