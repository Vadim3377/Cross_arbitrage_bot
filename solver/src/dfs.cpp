#include "dfs.hpp"

#include <algorithm>
#include <fstream>
#include <stdexcept>

#include <nlohmann/json.hpp>

using json = nlohmann::json;

namespace {

// Everything the recursion needs, passed by reference instead of globals.
struct DfsState {
    const Graph& graph;
    int start;
    int max_hops;
    std::vector<char> on_path;     // token already visited on the current path
    std::vector<int> path_edges;   // edge ids from S to the current token
    std::vector<Cycle>& out;
};

// A pool joins exactly two tokens. With no repeated tokens a pool can only
// reappear in a 2-hop cycle, but the check is cheap and keeps the rule plain.
bool pool_on_path(const DfsState& state, int pool) {
    for (int edge : state.path_edges) {
        if (state.graph.pool_ids[edge] == pool) {
            return true;
        }
    }
    return false;
}

// sum_w is added left to right, in hop order, exactly like the oracle.
Cycle make_cycle(const DfsState& state, int closing_edge) {
    Cycle cycle;
    cycle.tokens.push_back(state.start);
    cycle.sum_w = 0.0;
    std::vector<int> edges = state.path_edges;
    edges.push_back(closing_edge);
    for (int edge : edges) {
        cycle.pools.push_back(state.graph.pool_ids[edge]);
        cycle.dirs.push_back(state.graph.dirs[edge]);
        cycle.tokens.push_back(state.graph.targets[edge]);
        cycle.sum_w += state.graph.weights[edge];
    }
    return cycle;
}

void extend(DfsState& state, int token) {
    const Graph& graph = state.graph;
    for (int edge = graph.offsets[token]; edge < graph.offsets[token + 1]; ++edge) {
        int target = graph.targets[edge];
        if (pool_on_path(state, graph.pool_ids[edge])) {
            continue;
        }
        int hops = static_cast<int>(state.path_edges.size()) + 1;
        if (target == state.start) {
            if (hops >= 2) {
                state.out.push_back(make_cycle(state, edge));
            }
            continue;
        }
        if (state.on_path[target] || hops >= state.max_hops) {
            continue;
        }
        state.path_edges.push_back(edge);
        state.on_path[target] = 1;
        extend(state, target);
        state.on_path[target] = 0;
        state.path_edges.pop_back();
    }
}

bool canonical_less(const Cycle& a, const Cycle& b) {
    if (a.pools.size() != b.pools.size()) {
        return a.pools.size() < b.pools.size();
    }
    if (a.pools != b.pools) {
        return a.pools < b.pools;
    }
    return a.dirs < b.dirs;
}

}  // namespace

std::vector<Cycle> enumerate_cycles(const Graph& graph, int start, int max_hops) {
    std::vector<Cycle> cycles;
    DfsState state{graph, start, max_hops, std::vector<char>(graph.num_tokens, 0), {}, cycles};
    state.on_path[start] = 1;
    extend(state, start);
    return cycles;
}

void sort_canonical(std::vector<Cycle>& cycles) {
    std::sort(cycles.begin(), cycles.end(), canonical_less);
}

int count_negative(const std::vector<Cycle>& cycles) {
    int negative = 0;
    for (const Cycle& cycle : cycles) {
        if (cycle.sum_w < 0.0) {
            negative += 1;
        }
    }
    return negative;
}

void write_cycles_json(const std::vector<Cycle>& cycles, const Snapshot& snapshot,
                       const std::string& path) {
    json records = json::array();
    for (const Cycle& cycle : cycles) {
        json tokens = json::array();
        for (int token : cycle.tokens) {
            tokens.push_back(snapshot.tokens[token].address);
        }
        json record;
        record["pools"] = cycle.pools;
        record["dirs"] = cycle.dirs;
        record["tokens"] = tokens;
        record["sum_w"] = cycle.sum_w;
        records.push_back(record);
    }
    std::ofstream file(path);
    if (!file) {
        throw std::runtime_error("cannot write " + path);
    }
    file << records.dump() << "\n";
}
