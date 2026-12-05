// Snapshot loading: the file written by fetcher/discover.py.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

// An exact WETH amount: whole WETH plus the 18 fraction digits as an integer
// (so 1.5 WETH is {1, 500000000000000000}). Comparing these is exact, which
// keeps the --min-weth filter identical to the Python oracle's.
struct WethAmount {
    std::uint64_t whole;
    std::uint64_t fraction;
};

struct Token {
    std::string address;
    std::string symbol;
    int decimals;
};

// Reserves are double: enough to rank paths by log-price. Exact integer maths
// lives in Python, which re-checks every candidate the solver finds.
struct Pool {
    std::string address;
    std::string dex;
    std::string model;
    std::string token0;
    std::string token1;
    double reserve0;
    double reserve1;
    int fee_bps;
    WethAmount value_weth;
    // Input, valued in WETH, that moves the price 1%:
    // depth[0] for token0 -> token1, depth[1] for token1 -> token0.
    WethAmount depth[2];
    // Unix time of the pool's last state change (fetcher/staleness.py);
    // has_last_update is false in snapshots written before it existed.
    bool has_last_update = false;
    std::int64_t last_update_ts = 0;
};

struct Snapshot {
    std::uint64_t chain_id;
    std::uint64_t block;
    // Unix time of the snapshot block; absent in older snapshots, which
    // switches the staleness filter off.
    bool has_block_timestamp = false;
    std::int64_t block_timestamp = 0;
    std::vector<Token> tokens;
    std::vector<Pool> pools;
};

// Parse "12" or "12.345" (at most 18 decimals). Throws on anything else.
WethAmount parse_weth(const std::string& text);

bool weth_at_least(const WethAmount& value, const WethAmount& minimum);

// Reads plain JSON or gzip-compressed JSON (.json.gz, detected by its magic bytes).
// Throws with a clear message if the file is missing, unreadable or malformed.
Snapshot load_snapshot(const std::string& path);

// Index of the start token in snapshot.tokens. `start` is an address
// ("0x...", any letter case) or a symbol. Symbols are not unique on-chain
// (spam tokens reuse "WETH"), so a symbol matching several tokens throws
// instead of guessing; so does no match.
int find_start_token(const Snapshot& snapshot, const std::string& start);
