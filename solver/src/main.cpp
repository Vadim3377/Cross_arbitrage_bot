// Solver entry point (skeleton).
// Loads a snapshot written by fetcher/discover.py and prints what it contains.
//
// Reserves are uint112 on-chain, which does not fit in 64 bits, so they are
// parsed from decimal strings into unsigned __int128 (a GCC/Clang extension).

#include <cstdint>
#include <exception>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

using u128 = unsigned __int128;
using json = nlohmann::json;

struct Token {
    std::string address;
    std::string symbol;
    int decimals;
};

struct Pool {
    std::string address;
    std::string dex;
    std::string token0;
    std::string token1;
    u128 reserve0;
    u128 reserve1;
    int fee_bps;
};

struct Snapshot {
    std::uint64_t chain_id;
    std::uint64_t block;
    std::vector<Token> tokens;
    std::vector<Pool> pools;
};

// Parse a non-negative decimal string, failing on bad characters or overflow
// instead of silently wrapping around.
u128 parse_u128(const std::string& text) {
    if (text.empty()) {
        throw std::runtime_error("empty integer string");
    }
    const u128 max_value = ~static_cast<u128>(0);
    u128 value = 0;
    for (char c : text) {
        if (c < '0' || c > '9') {
            throw std::runtime_error("not a decimal integer: " + text);
        }
        u128 digit = static_cast<u128>(c - '0');
        if (value > (max_value - digit) / 10) {
            throw std::runtime_error("integer overflows 128 bits: " + text);
        }
        value = value * 10 + digit;
    }
    return value;
}

Snapshot load_snapshot(const std::string& path) {
    std::ifstream file(path);
    if (!file) {
        throw std::runtime_error("cannot open " + path);
    }
    json root = json::parse(file);

    Snapshot snapshot;
    snapshot.chain_id = root.at("chain_id").get<std::uint64_t>();
    snapshot.block = root.at("block").get<std::uint64_t>();

    for (const json& item : root.at("tokens")) {
        Token token;
        token.address = item.at("address").get<std::string>();
        token.symbol = item.at("symbol").get<std::string>();
        token.decimals = item.at("decimals").get<int>();
        snapshot.tokens.push_back(token);
    }

    for (const json& item : root.at("pools")) {
        Pool pool;
        pool.address = item.at("address").get<std::string>();
        pool.dex = item.at("dex").get<std::string>();
        pool.token0 = item.at("token0").get<std::string>();
        pool.token1 = item.at("token1").get<std::string>();
        pool.reserve0 = parse_u128(item.at("reserve0").get<std::string>());
        pool.reserve1 = parse_u128(item.at("reserve1").get<std::string>());
        pool.fee_bps = item.at("fee_bps").get<int>();
        snapshot.pools.push_back(pool);
    }
    return snapshot;
}

void print_summary(const Snapshot& snapshot) {
    std::map<std::string, int> pools_per_dex;
    for (const Pool& pool : snapshot.pools) {
        pools_per_dex[pool.dex] += 1;
    }

    std::cout << "chain_id: " << snapshot.chain_id << "\n";
    std::cout << "block: " << snapshot.block << "\n";
    std::cout << "tokens: " << snapshot.tokens.size() << "\n";
    std::cout << "pools: " << snapshot.pools.size() << "\n";
    for (const auto& entry : pools_per_dex) {
        std::cout << "  " << entry.first << ": " << entry.second << "\n";
    }
}

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: solver <snapshot.json>\n";
        return 2;
    }
    try {
        Snapshot snapshot = load_snapshot(argv[1]);
        print_summary(snapshot);
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << "\n";
        return 1;
    }
    return 0;
}
