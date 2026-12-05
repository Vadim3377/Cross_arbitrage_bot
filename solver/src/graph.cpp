#include "graph.hpp"

#include <cmath>
#include <stdexcept>

double edge_weight(double reserve_in, double reserve_out, int fee_bps) {
    // Same operations in the same order as oracle/brute.py, so both
    // implementations produce the same doubles.
    double gamma = 1.0 - static_cast<double>(fee_bps) / 10000.0;
    return -std::log(gamma * reserve_out / reserve_in);
}

bool is_stale(const Pool& pool, const Snapshot& snapshot, const StaleFilter& filter) {
    if (!filter.enabled || !snapshot.has_block_timestamp || !pool.has_last_update) {
        return false;
    }
    return snapshot.block_timestamp - pool.last_update_ts > filter.max_age_seconds;
}

namespace {

int lookup_token(const Graph& graph, const std::string& address) {
    auto found = graph.token_index.find(address);
    if (found == graph.token_index.end()) {
        throw std::runtime_error("pool uses a token missing from the snapshot: " + address);
    }
    return found->second;
}

// One directed edge before it is placed in the CSR arrays.
struct EdgeSpec {
    int from;
    int to;
    int pool;
    int dir;
    double weight;
};

// The kept edges, in snapshot pool order (direction 0 before 1), which is
// also the order the oracle adds them in.
std::vector<EdgeSpec> kept_edges(Graph& graph, const Snapshot& snapshot, const WethAmount& min_weth,
                                 const WethAmount& min_depth, const StaleFilter& stale) {
    std::vector<EdgeSpec> edges;
    for (int p = 0; p < static_cast<int>(snapshot.pools.size()); ++p) {
        const Pool& pool = snapshot.pools[p];
        if (!weth_at_least(pool.value_weth, min_weth)) {
            continue;
        }
        if (!pool.has_last_update) {
            graph.unknown_age += 1;
        }
        if (is_stale(pool, snapshot, stale)) {
            graph.stale_excluded += 1;
            continue;
        }
        int token0 = lookup_token(graph, pool.token0);
        int token1 = lookup_token(graph, pool.token1);
        if (weth_at_least(pool.depth[0], min_depth)) {
            edges.push_back({token0, token1, p, 0,
                             edge_weight(pool.reserve0, pool.reserve1, pool.fee_bps)});
        }
        if (weth_at_least(pool.depth[1], min_depth)) {
            edges.push_back({token1, token0, p, 1,
                             edge_weight(pool.reserve1, pool.reserve0, pool.fee_bps)});
        }
    }
    return edges;
}

int count_distinct_pools(const std::vector<EdgeSpec>& edges, int num_snapshot_pools) {
    std::vector<char> seen(num_snapshot_pools, 0);
    int count = 0;
    for (const EdgeSpec& edge : edges) {
        if (!seen[edge.pool]) {
            seen[edge.pool] = 1;
            count += 1;
        }
    }
    return count;
}

}  // namespace

Graph build_graph(const Snapshot& snapshot, const WethAmount& min_weth, const WethAmount& min_depth,
                  const StaleFilter& stale) {
    Graph graph;
    graph.num_tokens = static_cast<int>(snapshot.tokens.size());
    for (int i = 0; i < graph.num_tokens; ++i) {
        graph.token_index[snapshot.tokens[i].address] = i;
    }

    // Pass 1: which edges are kept, and how many leave each token.
    std::vector<EdgeSpec> edges = kept_edges(graph, snapshot, min_weth, min_depth, stale);
    graph.num_pools = count_distinct_pools(edges, static_cast<int>(snapshot.pools.size()));
    std::vector<int> out_degree(graph.num_tokens, 0);
    for (const EdgeSpec& edge : edges) {
        out_degree[edge.from] += 1;
    }

    // Prefix sums turn degrees into each token's starting position.
    graph.offsets.assign(graph.num_tokens + 1, 0);
    for (int u = 0; u < graph.num_tokens; ++u) {
        graph.offsets[u + 1] = graph.offsets[u] + out_degree[u];
    }

    int total = graph.offsets[graph.num_tokens];
    graph.targets.assign(total, 0);
    graph.weights.assign(total, 0.0);
    graph.pool_ids.assign(total, 0);
    graph.dirs.assign(total, 0);

    // Pass 2: write each edge into the next free slot of its source token.
    std::vector<int> next_slot(graph.offsets.begin(), graph.offsets.end() - 1);
    for (const EdgeSpec& edge : edges) {
        int slot = next_slot[edge.from];
        next_slot[edge.from] += 1;
        graph.targets[slot] = edge.to;
        graph.weights[slot] = edge.weight;
        graph.pool_ids[slot] = edge.pool;
        graph.dirs[slot] = edge.dir;
    }
    return graph;
}

int num_edges(const Graph& graph) {
    return graph.offsets[graph.num_tokens];
}

std::vector<int> edge_sources(const Graph& graph) {
    std::vector<int> sources(num_edges(graph), 0);
    for (int u = 0; u < graph.num_tokens; ++u) {
        for (int edge = graph.offsets[u]; edge < graph.offsets[u + 1]; ++edge) {
            sources[edge] = u;
        }
    }
    return sources;
}
