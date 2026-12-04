// Solver command line.
//
//   solver <snapshot.json>
//       Print what the snapshot contains.
//
//   solver dfs --snapshot F [--start 0xC02a...] [--k 3] [--min-weth 1] [--min-depth 1] [--out F]
//       Enumerate every cycle through --start (address, or a unique symbol;
//       default mainnet WETH) with 2..k hops over pools worth
//       at least --min-weth, using only swap directions whose 1% depth is at
//       least --min-depth. Print counts and the median runtime of 5 runs,
//       and optionally write the cycles as JSON.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <exception>
#include <iomanip>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

#include "dfs.hpp"
#include "graph.hpp"
#include "snapshot.hpp"

namespace {

const int TIMING_RUNS = 5;
// Mainnet WETH. The default start is the address, not the symbol "WETH",
// because spam tokens reuse that symbol.
const char* const WETH_ADDRESS = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2";

struct DfsOptions {
    std::string snapshot;
    std::string start = WETH_ADDRESS;
    int k = 3;
    std::string min_weth = "1";
    std::string min_depth = "1";
    std::string out;
};

void print_usage() {
    std::cerr << "usage:\n"
              << "  solver <snapshot.json>\n"
              << "  solver dfs --snapshot F [--start ADDRESS|SYMBOL] [--k 3] [--min-weth 1] [--min-depth 1] [--out F]\n";
}

// Flags come in "--name value" pairs; anything else is an error, so a typo
// never silently falls back to a default.
DfsOptions parse_dfs_options(int argc, char** argv) {
    DfsOptions options;
    for (int i = 2; i < argc; i += 2) {
        std::string flag = argv[i];
        if (i + 1 >= argc) {
            throw std::runtime_error("missing value for " + flag);
        }
        std::string value = argv[i + 1];
        if (flag == "--snapshot") {
            options.snapshot = value;
        } else if (flag == "--start") {
            options.start = value;
        } else if (flag == "--k") {
            options.k = std::stoi(value);
        } else if (flag == "--min-weth") {
            options.min_weth = value;
        } else if (flag == "--min-depth") {
            options.min_depth = value;
        } else if (flag == "--out") {
            options.out = value;
        } else {
            throw std::runtime_error("unknown option: " + flag);
        }
    }
    if (options.snapshot.empty()) {
        throw std::runtime_error("--snapshot is required");
    }
    if (options.k < 2) {
        throw std::runtime_error("--k must be at least 2");
    }
    return options;
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

int run_dfs(const DfsOptions& options) {
    Snapshot snapshot = load_snapshot(options.snapshot);
    WethAmount min_weth = parse_weth(options.min_weth);
    WethAmount min_depth = parse_weth(options.min_depth);
    Graph graph = build_graph(snapshot, min_weth, min_depth);
    int start = find_start_token(snapshot, options.start);

    // Timed: enumeration + canonical sort, the same span the oracle times.
    std::vector<double> run_ms;
    std::vector<Cycle> cycles;
    for (int run = 0; run < TIMING_RUNS; ++run) {
        auto run_start = std::chrono::steady_clock::now();
        cycles = enumerate_cycles(graph, start, options.k);
        sort_canonical(cycles);
        auto run_end = std::chrono::steady_clock::now();
        run_ms.push_back(std::chrono::duration<double, std::milli>(run_end - run_start).count());
    }

    std::cout << "pools: " << graph.num_pools << "\n";
    std::cout << "edges: " << num_edges(graph) << "\n";
    std::cout << "cycles: " << cycles.size() << "\n";
    std::cout << "negative cycles: " << count_negative(cycles) << "\n";
    std::cout << "runtime_ms (median of " << TIMING_RUNS << "): " << std::fixed
              << std::setprecision(3) << median(run_ms) << "\n";

    if (!options.out.empty()) {
        write_cycles_json(cycles, snapshot, options.out);
    }
    return 0;
}

// Each pool gives two directed edges. Counting the finite ones checks that
// every weight can be computed (no zero reserves, no fee >= 100%).
int count_finite_edges(const std::vector<Pool>& pools) {
    int finite = 0;
    for (const Pool& pool : pools) {
        if (std::isfinite(edge_weight(pool.reserve0, pool.reserve1, pool.fee_bps))) {
            finite += 1;
        }
        if (std::isfinite(edge_weight(pool.reserve1, pool.reserve0, pool.fee_bps))) {
            finite += 1;
        }
    }
    return finite;
}

int run_summary(const std::string& path) {
    Snapshot snapshot = load_snapshot(path);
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
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        print_usage();
        return 2;
    }
    try {
        std::string command = argv[1];
        if (command == "dfs") {
            return run_dfs(parse_dfs_options(argc, argv));
        }
        if (argc == 2) {
            return run_summary(command);
        }
        print_usage();
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << "\n";
        return 1;
    }
}
