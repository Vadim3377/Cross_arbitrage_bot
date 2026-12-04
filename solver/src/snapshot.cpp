#include "snapshot.hpp"

#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <system_error>

#include <nlohmann/json.hpp>

using json = nlohmann::json;

namespace {

const std::size_t WETH_DECIMALS = 18;

bool is_digits(const std::string& text) {
    if (text.empty()) {
        return false;
    }
    for (char c : text) {
        if (c < '0' || c > '9') {
            return false;
        }
    }
    return true;
}

// Reserves are written as decimal strings. Check the format first, because
// std::stod alone would also accept things like "1e5" or " 12abc".
double parse_reserve(const std::string& text) {
    if (!is_digits(text)) {
        throw std::runtime_error("reserve is not a decimal integer: " + text);
    }
    return std::stod(text);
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

}  // namespace

WethAmount parse_weth(const std::string& text) {
    std::string whole = text;
    std::string fraction;
    std::size_t dot = text.find('.');
    if (dot != std::string::npos) {
        whole = text.substr(0, dot);
        fraction = text.substr(dot + 1);
        if (!is_digits(fraction)) {
            throw std::runtime_error("not a WETH amount: " + text);
        }
    }
    if (!is_digits(whole)) {
        throw std::runtime_error("not a WETH amount: " + text);
    }
    if (fraction.size() > WETH_DECIMALS) {
        throw std::runtime_error("more than 18 decimals: " + text);
    }
    fraction.append(WETH_DECIMALS - fraction.size(), '0');

    WethAmount amount;
    amount.whole = std::stoull(whole);
    amount.fraction = std::stoull(fraction);
    return amount;
}

bool weth_at_least(const WethAmount& value, const WethAmount& minimum) {
    if (value.whole != minimum.whole) {
        return value.whole > minimum.whole;
    }
    return value.fraction >= minimum.fraction;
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
        pool.value_weth = parse_weth(item.at("value_weth").get<std::string>());
        snapshot.pools.push_back(pool);
    }
    return snapshot;
}

int find_token_by_symbol(const Snapshot& snapshot, const std::string& symbol) {
    for (std::size_t i = 0; i < snapshot.tokens.size(); ++i) {
        if (snapshot.tokens[i].symbol == symbol) {
            return static_cast<int>(i);
        }
    }
    throw std::runtime_error("start token not in snapshot: " + symbol);
}
