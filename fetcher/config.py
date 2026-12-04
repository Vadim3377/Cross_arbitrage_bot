"""Static configuration for pool discovery.

Kept in one module so every address and threshold the fetcher relies on can be
reviewed in one place. Addresses are verified on-chain at runtime, not trusted.
"""

CHAIN_ID: int = 1

MULTICALL3_ADDRESS: str = "0xcA11bde05977b3631167028862bE2a173976CA11"

ZERO_ADDRESS: str = "0x0000000000000000000000000000000000000000"

V2_FACTORIES: dict[str, str] = {
    "uniswap_v2": "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f",
    "sushiswap": "0xC0AEe478e3658e2610c5F7A4A2E1777cE9e4f2Ac",
}

V2_FEE_BPS: int = 30

V3_DEX_NAME: str = "uniswap_v3"
V3_FACTORY: str = "0x1F98431c8aD98523631AE4a59f267346ea31F984"

# V3 fee tiers in hundredths of a basis point ("pips"), as the factory uses them.
V3_FEE_TIERS: list[int] = [100, 500, 3000, 10000]
PIPS_PER_BPS: int = 100

# A known factory setting used to prove the V3 factory address is genuine.
V3_CHECK_FEE: int = 3000
V3_CHECK_TICK_SPACING: int = 60

DEX_NAMES: list[str] = ["uniswap_v2", "sushiswap", V3_DEX_NAME]

MODEL_V2: str = "v2"
MODEL_V3_VIRTUAL: str = "v3_virtual"

# Liquid mainnet ERC-20s as {expected on-chain symbol: checksummed address}.
# Written from memory, so discover.py checks every entry on-chain
# (checksum, symbol(), decimals()) and refuses to run if any is wrong.
TOKEN_WHITELIST: dict[str, str] = {
    "WETH": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    "USDC": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    "USDT": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    "DAI": "0x6B175474E89094C44Da98b954EedeAC495271d0F",
    "WBTC": "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599",
    "LINK": "0x514910771AF9Ca656af840dff83E8264EcF986CA",
    "UNI": "0x1f9840a85d5aF5bf1D1762F925BDADdC4201F984",
    "AAVE": "0x7Fc66500c84A76Ad7e9c93437bFc5Ac33E2DDaE9",
    "MKR": "0x9f8F72aA9304c8B593d555F12eF6589cC3A579A2",
    "CRV": "0xD533a949740bb3306d119CC777fa900bA034cd52",
    "LDO": "0x5A98FcBEA516Cf06857215779Fd812CA3beF1B32",
    "SNX": "0xC011a73ee8576Fb46F5E1c5751cA3B9Fe0af2a6F",
    "COMP": "0xc00e94Cb662C3520282E6f5717214004A7f26888",
    "SUSHI": "0x6B3595068778DD592e39A122f4f5a5cF09C90fE2",
    "YFI": "0x0bc529c00C6401aEF6D220BE8C6Ea1667F6Ad93e",
    "BAL": "0xba100000625a3754423978a60c9317c58a424e3D",
    "MATIC": "0x7D1AfA7B718fb893dB30A3aBc0Cfc608AaCfeBB0",
    "SHIB": "0x95aD61b0a150d79219dCF64E1E6Cc01f0B64C4cE",
    "PEPE": "0x6982508145454Ce325dDbE47a25d4ec3d2311933",
    "APE": "0x4d224452801ACEd8B2F0aebE155379bb5D594381",
    "FXS": "0x3432B6A60D23Ca0dFCa7761B7ab56459D9C964D0",
    "FRAX": "0x853d955aCEf822Db058eb8505911ED77F175b99e",
    "1INCH": "0x111111111117dC0aa78b770fA6A738034120C302",
    "ENS": "0xC18360217D8F7Ab5e7c516566761Ea12Ce7F9D72",
    "GRT": "0xc944E90C64B2c07662A292be6244BDf05Cda44a7",
    "RPL": "0xD33526068D116cE69F19A9ee46F0bd304F21A51f",
    "stETH": "0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84",
    "wstETH": "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0",
    "rETH": "0xae78736Cd615f374D3085123A210448E74Fc6393",
    "cbETH": "0xBe9895146f7AF43049ca1c1AE358B0541Ea49704",
    "LUSD": "0x5f98805A4E8be255a32880FDeC7F6728C6568bA0",
    "GNO": "0x6810e776880C02933D47DB1b9fc05908e5386b96",
    "ZRX": "0xE41d2489571d322189246DaFA5ebDe1F4699F498",
    "BAT": "0x0D8775F648430679A709E98d2b0Cb6250d2887EF",
    "MANA": "0x0F5D2fB29fb7d3CFeE444a200298f468908cC942",
    "SAND": "0x3845badAde8e6dFF049820680d1F14bD3903a5d0",
    "AXS": "0xBB0E17EF65F82Ab018d8EDd776e8DD940327B28b",
    "CVX": "0x4e3FBD56CD56c3e72c1403e103b45Db9da5B9D2B",
    "DYDX": "0x92D6C1e31e14520e676a687F0a93788B716BEff5",
    "IMX": "0xF57e7e7C23978C3cAEC3C3548E3D615c346e79fF",
    "KNC": "0xdeFA4e8a7bcBA345F687a2f1456F5Edd9CE97202",
    "PAXG": "0x45804880De22913dAFE09f4980848ECE6EcbAf78",
}

WETH_SYMBOL: str = "WETH"

# Pin the snapshot a couple of blocks behind head to avoid reorged blocks.
BLOCK_OFFSET_FROM_LATEST: int = 2

WEI_PER_WETH: int = 10**18

# Default minimum pool value for the printed summary (consumers take their own).
MIN_LIQUIDITY_WETH: int = 1

# Pools worth less than this are not written to the snapshot at all.
SNAPSHOT_MIN_VALUE_WEI: int = 10**17

# A token gets a WETH price only from a WETH pool worth at least this much;
# a price read from a tinier pool is too easy to distort.
PRICE_REFERENCE_MIN_WEI: int = 10**18

# V3 pools worth at least this much get their tick data fetched.
TICK_DATA_MIN_VALUE_WEI: int = 10**18
# Bitmap words fetched on each side of the current one. One word covers
# 256 x tickSpacing ticks, e.g. about +-46% in price for tickSpacing 60.
TICK_WORDS_EACH_SIDE: int = 3

# Meta-file tables: (label in WETH, value in wei).
VALUE_THRESHOLDS_WETH: list[tuple[str, int]] = [
    ("0.1", 10**17),
    ("1", 10**18),
    ("10", 10 * 10**18),
    ("100", 100 * 10**18),
]
DEPTH_THRESHOLDS_WETH: list[tuple[str, int]] = [
    ("0.1", 10**17),
    ("1", 10**18),
    ("10", 10 * 10**18),
]

MULTICALL_BATCH_SIZE: int = 500
MAX_BATCH_RETRIES: int = 3

# Factory deployment blocks: logs are scanned from here. Verified at runtime
# (no contract code one block earlier, code at this block).
V2_FACTORY_DEPLOY_BLOCKS: dict[str, int] = {
    "uniswap_v2": 10000835,
    "sushiswap": 10794229,
}
V3_FACTORY_DEPLOY_BLOCK: int = 12369621

# eth_getLogs block range: start here, shrink when the RPC refuses (too
# many results, or a timeout), and double after a few successes in a row.
# Creation events are sparse, so wide ranges usually fit under the
# provider's result cap (Infura: 10,000 logs per request).
LOGS_INITIAL_BLOCK_RANGE: int = 500_000
LOGS_MAX_BLOCK_RANGE: int = 2_000_000
LOGS_GROW_AFTER_SUCCESSES: int = 3
