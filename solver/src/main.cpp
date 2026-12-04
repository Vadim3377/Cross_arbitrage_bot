// Solver entry point (skeleton).
// Loads a snapshot written by fetcher/discover.py and prints what it contains.
//
// Reserves are parsed into double. The solver only needs them to rank paths
// by log-price, where double's ~15-16 significant digits are plenty. Exact
// integer maths (what a trade really returns) lives in Python, which checks
// every candidate the solver finds. This also keeps the code portable: a
// 128-bit integer type would be a GCC/Clang-only extension.

#include <cmath>
#include <cstdint>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

using json = nlohmann::json;

struct Token {
    std::string address;
    std::string symbol;
    int decimals;
};

struct Pool {
    std::string address;
    std::string dex;
    std::string model;
    std::string token0;
    std::string token1;
    double reserve0;
    double reserve1;
    int fee_bps;
};

struct Snapshot {
    std::uint64_t chain_id;
    std::uint64_t block;
    std::vector<Token> tokens;
    std::vector<Pool> pools;
};

// Reserves are written as decimal strings. Check the format first, because
// std::stod alone would also accept things like "1e5" or " 12abc".
double parse_reserve(const std::string& text) {
    if (text.empty()) {
        throw std::runtime_error("empty reserve string");
    }
    for (char c : text) {
        if (c < '0' || c > '9') {
            throw std::runtime_error("reserve is not a decimal integer: " + text);
        }
    }
    return std::stod(text);
}

// Weight of the edge "swap token_in -> token_out" through one pool:
//   w = -ln(gamma * R_out / R_in),  gamma = 1 - fee_bps / 10000.
// gamma * R_out / R_in is the marginal exchange rate after fees, so a cycle
// whose weights sum to less than zero multiplies money by more than one.
double edge_weight(double reserve_in, double reserve_out, int fee_bps) {
    double gamma = 1.0 - static_cast<double>(fee_bps) / 10000.0;
    return -std::log(gamma * reserve_out / reserve_in);
}

// Fail with a clear message on a bad path instead of a confusing parse error.
// A directory, for example, can be "opened" on some systems but not read.
void check_snapshot_path(const std::string& path) {
    std::error_code error;
    if (!std::filesystem::exists(path, error)) {
        throw std::runtime_error("snapshot not found: " + path);
    }
    if (!std::filesystem::is_regular_file(path, error)) {
        throw std::runtime_error("snapshot is not a regular file: " + path);
    }
}

Snapshot load_snapshot(const std::string& path) {
    check_snapshot_path(path);
    std::ifstream file(path);
    if (!file) {
        throw std::runtime_error("cannot read snapshot: " + path);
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
        pool.model = item.at("model").get<std::string>();
        pool.token0 = item.at("token0").get<std::string>();
        pool.token1 = item.at("token1").get<std::string>();
        pool.reserve0 = parse_reserve(item.at("reserve0").get<std::string>());
        pool.reserve1 = parse_reserve(item.at("reserve1").get<std::string>());
        pool.fee_bps = item.at("fee_bps").get<int>();
        snapshot.pools.push_back(pool);
    }
    return snapshot;
}

// Each pool gives two directed edges. Counting the finite ones checks that
// every weight can be computed (no zero reserves, no fee >= 100%).
int count_finite_edges(const std::vector<Pool>& pools) {
    int finite = 0;
    for (const Pool& pool : pools) {
        double forward = edge_weight(pool.reserve0, pool.reserve1, pool.fee_bps);
        double backward = edge_weight(pool.reserve1, pool.reserve0, pool.fee_bps);
        if (std::isfinite(forward)) {
            finite += 1;
        }
        if (std::isfinite(backward)) {
            finite += 1;
        }
    }
    return finite;
}

void print_summary(const Snapshot& snapshot) {
    std::map<std::string, int> pools_per_dex;
    std::map<std::string, int> pools_per_model;
    for (const Pool& pool : snapshot.pools) {
        pools_per_dex[pool.dex] += 1;
        pools_per_model[pool.model] += 1;
    }

    std::cout << "chain_id: " << snapshot.chain_id << "\n";
    std::cout << "block: " << snapshot.block << "\n";
    std::cout << "tokens: " << snapshot.tokens.size() << "\n";
    std::cout << "pools: " << snapshot.pools.size() << "\n";
    for (const auto& entry : pools_per_dex) {
        std::cout << "  dex " << entry.first << ": " << entry.second << "\n";
    }
    for (const auto& entry : pools_per_model) {
        std::cout << "  model " << entry.first << ": " << entry.second << "\n";
    }
    std::cout << "directed edges with finite weight: "
              << count_finite_edges(snapshot.pools) << " of "
              << 2 * snapshot.pools.size() << "\n";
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
