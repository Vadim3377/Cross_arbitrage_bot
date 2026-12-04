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
};

struct Snapshot {
    std::uint64_t chain_id;
    std::uint64_t block;
    std::vector<Token> tokens;
    std::vector<Pool> pools;
};

// Parse "12" or "12.345" (at most 18 decimals). Throws on anything else.
WethAmount parse_weth(const std::string& text);

bool weth_at_least(const WethAmount& value, const WethAmount& minimum);

// Throws with a clear message if the file is missing, unreadable or malformed.
Snapshot load_snapshot(const std::string& path);

// Index of the token with this symbol in snapshot.tokens. Throws if absent.
int find_token_by_symbol(const Snapshot& snapshot, const std::string& symbol);
