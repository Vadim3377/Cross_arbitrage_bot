#include "cycles.hpp"

#include <algorithm>
#include <fstream>
#include <stdexcept>

#include <nlohmann/json.hpp>

using json = nlohmann::json;

void clear_store(CycleStore& store) {
    store.num_found = 0;
    store.num_negative = 0;
    store.num_kept = 0;
    store.num_kept_edges = 0;
    store.nodes_visited = 0;
    store.branches_cut = 0;
    store.offsets.clear();
    store.offsets.push_back(0);
    store.edges.clear();
    store.sum_w.clear();
    store.simple.clear();
}

void reserve_store(CycleStore& store, std::int64_t num_cycles, std::int64_t num_edges) {
    store.offsets.reserve(static_cast<std::size_t>(num_cycles + 1));
    store.sum_w.reserve(static_cast<std::size_t>(num_cycles));
    store.edges.reserve(static_cast<std::size_t>(num_edges));
    store.simple.reserve(static_cast<std::size_t>(num_cycles));
}

void add_cycle(CycleStore& store, const std::vector<int>& path_edges, int closing_edge, double sum_w) {
    store.num_found += 1;
    if (sum_w < 0.0) {
        store.num_negative += 1;
    }
    if (store.negative_only && !(sum_w < 0.0)) {
        return;
    }
    store.num_kept += 1;
    store.num_kept_edges += static_cast<std::int64_t>(path_edges.size());
    if (closing_edge >= 0) {
        store.num_kept_edges += 1;
    }
    if (store.count_only) {
        return;
    }
    store.edges.insert(store.edges.end(), path_edges.begin(), path_edges.end());
    if (closing_edge >= 0) {
        store.edges.push_back(closing_edge);
    }
    store.offsets.push_back(static_cast<int>(store.edges.size()));
    store.sum_w.push_back(sum_w);
}

int store_size(const CycleStore& store) {
    return static_cast<int>(store.sum_w.size());
}

int cycle_hops(const CycleStore& store, int cycle) {
    return store.offsets[cycle + 1] - store.offsets[cycle];
}

namespace {

// Lexicographic comparison of one per-edge field (pool or dir) along two
// cycles of the same length.
int compare_field(const CycleStore& store, const std::vector<int>& field, int a, int b) {
    int hops = cycle_hops(store, a);
    for (int i = 0; i < hops; ++i) {
        int value_a = field[store.edges[store.offsets[a] + i]];
        int value_b = field[store.edges[store.offsets[b] + i]];
        if (value_a != value_b) {
            if (value_a < value_b) {
                return -1;
            }
            return 1;
        }
    }
    return 0;
}

// (hops, pools, dirs), the key of oracle/brute.py canonical_order.
bool canonical_less(const CycleStore& store, const Graph& graph, int a, int b) {
    int hops_a = cycle_hops(store, a);
    int hops_b = cycle_hops(store, b);
    if (hops_a != hops_b) {
        return hops_a < hops_b;
    }
    int by_pool = compare_field(store, graph.pool_ids, a, b);
    if (by_pool != 0) {
        return by_pool < 0;
    }
    return compare_field(store, graph.dirs, a, b) < 0;
}

}  // namespace

std::vector<int> canonical_order(const CycleStore& store, const Graph& graph) {
    std::vector<int> order(store_size(store));
    for (int i = 0; i < store_size(store); ++i) {
        order[i] = i;
    }
    std::sort(order.begin(), order.end(), [&store, &graph](int a, int b) {
        return canonical_less(store, graph, a, b);
    });
    return order;
}

std::string cycles_to_json(const CycleStore& store, const std::vector<int>& order,
                           const Graph& graph, const Snapshot& snapshot) {
    bool with_simple = store.simple.size() == store.sum_w.size();
    json records = json::array();
    for (int cycle : order) {
        int first = store.offsets[cycle];
        int last = store.offsets[cycle + 1] - 1;
        json pools = json::array();
        json dirs = json::array();
        json tokens = json::array();
        // A cycle ends where it starts: the first hop leaves the last hop's target.
        tokens.push_back(snapshot.tokens[graph.targets[store.edges[last]]].address);
        for (int i = first; i <= last; ++i) {
            int edge = store.edges[i];
            pools.push_back(graph.pool_ids[edge]);
            dirs.push_back(graph.dirs[edge]);
            tokens.push_back(snapshot.tokens[graph.targets[edge]].address);
        }
        json record;
        record["pools"] = pools;
        record["dirs"] = dirs;
        record["tokens"] = tokens;
        record["sum_w"] = store.sum_w[cycle];
        if (with_simple) {
            record["simple"] = store.simple[cycle] != 0;
        }
        records.push_back(record);
    }
    return records.dump() + "\n";
}

void write_text_file(const std::string& text, const std::string& path) {
    std::ofstream file(path, std::ios::binary);
    if (!file) {
        throw std::runtime_error("cannot write " + path);
    }
    file << text;
}
