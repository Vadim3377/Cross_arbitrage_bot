#include "snapshot.hpp"

#include <cctype>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <system_error>
#include <vector>

#include <nlohmann/json.hpp>
#include <zlib.h>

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

std::string read_file(const std::string& path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) {
        throw std::runtime_error("cannot read snapshot: " + path);
    }
    std::string bytes((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    return bytes;
}

bool is_gzip(const std::string& bytes) {
    return bytes.size() >= 2 && static_cast<unsigned char>(bytes[0]) == 0x1f &&
           static_cast<unsigned char>(bytes[1]) == 0x8b;
}

// A whole gzip file (one or more members) into memory, with zlib.
std::string gunzip(const std::string& compressed, const std::string& path) {
    z_stream stream{};
    // 16 + MAX_WBITS: expect a gzip header and trailer, not a raw zlib stream.
    if (inflateInit2(&stream, 16 + MAX_WBITS) != Z_OK) {
        throw std::runtime_error("zlib init failed: " + path);
    }
    stream.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(compressed.data()));
    stream.avail_in = static_cast<uInt>(compressed.size());
    std::string out;
    std::vector<char> buffer(1 << 20);
    int status = Z_OK;
    while (true) {
        stream.next_out = reinterpret_cast<Bytef*>(buffer.data());
        stream.avail_out = static_cast<uInt>(buffer.size());
        status = inflate(&stream, Z_NO_FLUSH);
        if (status != Z_OK && status != Z_STREAM_END) {
            inflateEnd(&stream);
            throw std::runtime_error("corrupt gzip snapshot: " + path);
        }
        out.append(buffer.data(), buffer.size() - stream.avail_out);
        if (status == Z_STREAM_END) {
            if (stream.avail_in == 0) {
                break;
            }
            inflateReset(&stream);  // a further gzip member follows
        }
    }
    inflateEnd(&stream);
    return out;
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
    // Plain JSON or gzip-compressed JSON (.json.gz), told apart by the gzip
    // magic bytes rather than the file name.
    std::string bytes = read_file(path);
    if (is_gzip(bytes)) {
        bytes = gunzip(bytes, path);
    }
    json root = json::parse(bytes);

    Snapshot snapshot;
    snapshot.chain_id = root.at("chain_id").get<std::uint64_t>();
    snapshot.block = root.at("block").get<std::uint64_t>();
    if (root.contains("block_timestamp")) {
        snapshot.has_block_timestamp = true;
        snapshot.block_timestamp = root.at("block_timestamp").get<std::int64_t>();
    }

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
        const json& depth = item.at("depth_1pct_weth");
        pool.depth[0] = parse_weth(depth.at(0).get<std::string>());
        pool.depth[1] = parse_weth(depth.at(1).get<std::string>());
        if (item.contains("last_update_ts")) {
            pool.has_last_update = true;
            pool.last_update_ts = item.at("last_update_ts").get<std::int64_t>();
        }
        snapshot.pools.push_back(pool);
    }
    return snapshot;
}

namespace {

std::string to_lower(std::string text) {
    for (char& c : text) {
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    }
    return text;
}

bool token_matches(const Token& token, const std::string& start) {
    if (start.rfind("0x", 0) == 0) {
        return to_lower(token.address) == to_lower(start);
    }
    return token.symbol == start;
}

}  // namespace

int find_start_token(const Snapshot& snapshot, const std::string& start) {
    std::vector<int> matches;
    for (std::size_t i = 0; i < snapshot.tokens.size(); ++i) {
        if (token_matches(snapshot.tokens[i], start)) {
            matches.push_back(static_cast<int>(i));
        }
    }
    if (matches.empty()) {
        throw std::runtime_error("start token not in snapshot: " + start);
    }
    if (matches.size() > 1) {
        throw std::runtime_error("symbol " + start + " matches " + std::to_string(matches.size()) +
                                 " tokens; pass the token address instead");
    }
    return matches[0];
}
