// Solver command line.
//
//   solver <snapshot.json>
//       Print what the snapshot contains.
//
//   solver {dfs, pruned, auto, bf, dp} --snapshot F [--start 0xC02a...] [--k 3]
//          [--min-weth 1] [--min-depth 1] [--out F | --count-only]
//          [--runs 5] [--budget-ms 0] [--max-stale-days 30|off]
//       Build the graph from pools worth at least --min-weth, keeping only
//       swap directions whose 1% depth is at least --min-depth, and dropping
//       pools whose state last changed more than --max-stale-days before the
//       snapshot block (default 30; "off" keeps them; snapshots without
//       timestamps are not filtered). Look for
//       cycles through --start (address, or a unique symbol; default
//       mainnet WETH):
//         dfs     every simple cycle with 2..k hops (dfs.hpp)
//         pruned  the negative ones among them, pruned search (pruned.hpp)
//         auto    the negative ones, via dfs or pruned by k (PRUNED_FROM_K)
//         bf      negative cycles found by Bellman-Ford/SPFA (bellman_ford.hpp)
//         dp      cheapest closed walk of each length 1..k (hop_dp.hpp)
//       Print counts and two median timings over the timed runs:
//         enumeration_ms  the solver filling the cycle store
//         output_ms       canonical sort + JSON serialisation
//       and every run's enumeration time (enumeration_runs_ms), so callers
//       can take other statistics. --runs sets the number of timed runs
//       (default 5). --budget-ms B keeps running after those while the timed
//       total is under B ms, up to MAX_RUNS: cheap cases then get enough
//       runs for a tail percentile, slow ones stay at --runs.
//       --out writes the JSON. --count-only times enumeration alone: cycles
//       are counted, never stored, sorted or serialised.
//       dfs keeps only negative cycles unless --all is given; the other
//       solvers only ever report negative cycles, so --all is dfs-only.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cmath>
#include <exception>
#include <iomanip>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

#include "bellman_ford.hpp"
#include "cycles.hpp"
#include "dfs.hpp"
#include "graph.hpp"
#include "hop_dp.hpp"
#include "pruned.hpp"
#include "snapshot.hpp"

namespace {

const int DEFAULT_RUNS = 5;
// Upper limit on timed runs when --budget-ms asks for more than --runs.
// A sanity bound, so a near-zero run time cannot loop for very long.
const int MAX_RUNS = 1000;
// Mainnet WETH. The default start is the address, not the symbol "WETH",
// because spam tokens reuse that symbol.
const char* const WETH_ADDRESS = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2";
// "auto" uses the pruned DFS from this k on, the plain DFS below it. Fitted
// to measurements on snapshot 26558577 (README, Path finding): at k = 2 and 3
// the plain DFS was faster on median under every filter tried (259 to 30,975
// pools), at k = 4 the pruned DFS was faster under every filter. The pool
// count did not move the crossover in that range, so the rule uses k only.
const int PRUNED_FROM_K = 4;
// Staleness filter default, in days (fetcher/staleness.py DEFAULT_MAX_STALE_DAYS).
const char* const DEFAULT_MAX_STALE_DAYS = "30";
const std::int64_t SECONDS_PER_DAY = 86400;

struct SolverOptions {
    std::string command;
    std::string snapshot;
    std::string start = WETH_ADDRESS;
    int k = 3;
    std::string min_weth = "1";
    std::string min_depth = "1";
    std::string out;
    bool count_only = false;
    bool all = false;
    int runs = DEFAULT_RUNS;
    double budget_ms = 0.0;
    std::string max_stale_days = DEFAULT_MAX_STALE_DAYS;
};

void print_usage() {
    std::cerr << "usage:\n"
              << "  solver <snapshot.json>\n"
              << "  solver {dfs,pruned,auto,bf,dp} --snapshot F [--start ADDRESS|SYMBOL] [--k 3] [--min-weth 1]"
                 " [--min-depth 1] [--out F | --count-only] [--all]"
                 " [--runs 5] [--budget-ms 0] [--max-stale-days 30|off]\n";
}

bool is_solver_command(const std::string& command) {
    return command == "dfs" || command == "pruned" || command == "auto" || command == "bf" ||
           command == "dp";
}

// Which DFS "auto" runs, and the reason printed with it. Both return the
// same cycles (the negative ones), so the choice only affects speed.
std::string choose_dfs(int k, std::string& reason) {
    if (k >= PRUNED_FROM_K) {
        reason = "k = " + std::to_string(k) + " >= " + std::to_string(PRUNED_FROM_K) +
                 ": pruned was faster at every measured k >= 4";
        return "pruned";
    }
    reason = "k = " + std::to_string(k) + " < " + std::to_string(PRUNED_FROM_K) +
             ": plain was faster on median at every measured k <= 3 (building the bound table costs more than it cuts)";
    return "dfs";
}

// Flags come in "--name value" pairs, except the bare --count-only and --all. Anything
// else is an error, so a typo never silently falls back to a default.
SolverOptions parse_solver_options(int argc, char** argv) {
    SolverOptions options;
    options.command = argv[1];
    int i = 2;
    while (i < argc) {
        std::string flag = argv[i];
        if (flag == "--count-only") {
            options.count_only = true;
            i += 1;
            continue;
        }
        if (flag == "--all") {
            options.all = true;
            i += 1;
            continue;
        }
        if (i + 1 >= argc) {
            throw std::runtime_error("missing value for " + flag);
        }
        std::string value = argv[i + 1];
        i += 2;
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
        } else if (flag == "--runs") {
            options.runs = std::stoi(value);
        } else if (flag == "--budget-ms") {
            options.budget_ms = std::stod(value);
        } else if (flag == "--max-stale-days") {
            options.max_stale_days = value;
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
    if (options.runs < 1 || options.runs > MAX_RUNS) {
        throw std::runtime_error("--runs must be between 1 and " + std::to_string(MAX_RUNS));
    }
    if (options.budget_ms < 0.0) {
        throw std::runtime_error("--budget-ms must not be negative");
    }
    if (options.count_only && !options.out.empty()) {
        throw std::runtime_error("--count-only produces no cycles to write; drop --out");
    }
    if (options.all && options.command != "dfs") {
        throw std::runtime_error("--all only applies to dfs (other solvers report negative cycles only)");
    }
    return options;
}

// "off", or a whole number of days >= 0.
StaleFilter parse_stale_filter(const std::string& text) {
    StaleFilter filter;
    if (text == "off") {
        return filter;
    }
    if (text.empty()) {
        throw std::runtime_error("--max-stale-days is empty");
    }
    for (char c : text) {
        if (c < '0' || c > '9') {
            throw std::runtime_error("--max-stale-days must be a whole number of days or off: " + text);
        }
    }
    filter.enabled = true;
    filter.max_age_seconds = std::stoll(text) * SECONDS_PER_DAY;
    return filter;
}

// One line saying what the staleness filter did.
void print_stale_line(const SolverOptions& options, const Snapshot& snapshot, const StaleFilter& filter,
                      const Graph& graph) {
    std::cout << "stale filter: ";
    if (!filter.enabled) {
        std::cout << "off";
    } else if (!snapshot.has_block_timestamp) {
        std::cout << "off (snapshot has no block_timestamp)";
    } else {
        std::cout << "max " << options.max_stale_days << " days, excluded " << graph.stale_excluded << " pools";
    }
    std::cout << "; pools of unknown age: " << graph.unknown_age << "\n";
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

// Whether to do another timed run: always until --runs are done, then only
// while the timed total is under --budget-ms and MAX_RUNS is not reached.
bool another_run(const SolverOptions& options, int runs_done, double total_ms) {
    if (runs_done < options.runs) {
        return true;
    }
    if (runs_done >= MAX_RUNS) {
        return false;
    }
    return total_ms < options.budget_ms;
}

double elapsed_ms(std::chrono::steady_clock::time_point from, std::chrono::steady_clock::time_point to) {
    return std::chrono::duration<double, std::milli>(to - from).count();
}

// One run of the chosen solver into store. Returns the milliseconds spent
// building the pruned DFS's best_back table (already part of the run), so it
// can also be reported on its own; 0 for the other solvers.
double solve(const std::string& command, const Graph& graph, int start, int k, CycleStore& store) {
    double best_back_ms = 0.0;
    if (command == "dfs") {
        enumerate_cycles(graph, start, k, store);
    } else if (command == "pruned") {
        auto table_start = std::chrono::steady_clock::now();
        BestBack best_back = compute_best_back(graph, start, k);
        best_back_ms = elapsed_ms(table_start, std::chrono::steady_clock::now());
        pruned_dfs(graph, start, k, best_back, store);
    } else if (command == "bf") {
        find_negative_cycles_bf(graph, start, store);
    } else if (command == "dp") {
        hop_dp_cycles(graph, start, k, store);
    } else {
        throw std::runtime_error("unknown solver: " + command);
    }
    return best_back_ms;
}

// Solver-specific counts, available only when cycles were stored.
void print_extra_counts(const SolverOptions& options, const CycleStore& store, const Graph& graph,
                        int start) {
    if (options.command == "bf") {
        std::cout << "through start within k hops: "
                  << count_through_start(store, graph, start, options.k) << "\n";
    }
    if (options.command == "dp") {
        std::cout << "simple cycles: " << count_simple(store) << "\n";
    }
}

// Every timed run's enumeration time, in run order, on one line.
void print_run_times(const std::vector<double>& enumeration_ms) {
    std::cout << std::setprecision(6) << "enumeration_runs_ms:";
    for (double value : enumeration_ms) {
        std::cout << " " << value;
    }
    std::cout << "\n";
}

int run_solver(const SolverOptions& options) {
    Snapshot snapshot = load_snapshot(options.snapshot);
    StaleFilter stale = parse_stale_filter(options.max_stale_days);
    Graph graph = build_graph(snapshot, parse_weth(options.min_weth), parse_weth(options.min_depth), stale);
    int start = find_start_token(snapshot, options.start);

    // "auto" resolves to the plain or the pruned DFS before anything runs.
    std::string solver = options.command;
    std::string auto_reason;
    if (options.command == "auto") {
        solver = choose_dfs(options.k, auto_reason);
    }

    // Untimed warm-up that only counts. Its totals are the exact capacity the
    // store needs, so the timed runs never reallocate; clear_store keeps it.
    CycleStore store;
    store.negative_only = solver == "dfs" && !options.all;
    store.count_only = true;
    solve(solver, graph, start, options.k, store);
    if (!options.count_only) {
        reserve_store(store, store.num_kept, store.num_kept_edges);
    }
    store.count_only = options.count_only;

    std::vector<double> enumeration_ms;
    std::vector<double> output_ms;
    std::vector<double> best_back_ms;
    std::string text;
    double total_ms = 0.0;
    while (another_run(options, static_cast<int>(enumeration_ms.size()), total_ms)) {
        clear_store(store);
        auto run_start = std::chrono::steady_clock::now();
        best_back_ms.push_back(solve(solver, graph, start, options.k, store));
        auto enumerated = std::chrono::steady_clock::now();
        if (!options.count_only) {
            std::vector<int> order = canonical_order(store, graph);
            text = cycles_to_json(store, order, graph, snapshot);
        }
        auto output_done = std::chrono::steady_clock::now();
        enumeration_ms.push_back(elapsed_ms(run_start, enumerated));
        output_ms.push_back(elapsed_ms(enumerated, output_done));
        total_ms += elapsed_ms(run_start, output_done);
    }
    int runs = static_cast<int>(enumeration_ms.size());

    std::cout << "solver: " << solver << "\n";
    if (options.command == "auto") {
        std::cout << "auto chose: " << solver << " (" << auto_reason << ")\n";
    }
    std::cout << "k: " << options.k << "\n";
    std::cout << "pools: " << graph.num_pools << "\n";
    print_stale_line(options, snapshot, stale, graph);
    std::cout << "edges: " << num_edges(graph) << "\n";
    std::cout << "cycles: " << store.num_found << "\n";
    std::cout << "negative cycles: " << store.num_negative << "\n";
    std::cout << "output cycles: " << store.num_kept << "\n";
    if (!options.count_only) {
        print_extra_counts(options, store, graph, start);
    }
    if (solver == "dfs" || solver == "pruned") {
        std::cout << "nodes visited: " << store.nodes_visited << "\n";
        std::cout << "branches cut: " << store.branches_cut << "\n";
    }
    std::cout << std::fixed << std::setprecision(3);
    std::cout << "enumeration_ms (median of " << runs << "): " << median(enumeration_ms) << "\n";
    if (solver == "pruned") {
        std::cout << "  of which best_back_ms (median of " << runs << "): "
                  << median(best_back_ms) << "\n";
    }
    if (options.count_only) {
        std::cout << "output_ms: none (--count-only)\n";
    } else {
        std::cout << "output_ms (median of " << runs << "): " << median(output_ms) << "\n";
    }
    print_run_times(enumeration_ms);

    if (!options.out.empty()) {
        write_text_file(text, options.out);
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
        if (is_solver_command(command)) {
            return run_solver(parse_solver_options(argc, argv));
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
