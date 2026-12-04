#include "graph.hpp"

#include <cmath>
#include <stdexcept>

double edge_weight(double reserve_in, double reserve_out, int fee_bps) {
    // Same operations in the same order as oracle/brute.py, so both
    // implementations produce the same doubles.
    double gamma = 1.0 - static_cast<double>(fee_bps) / 10000.0;
    return -std::log(gamma * reserve_out / reserve_in);
}

namespace {

int lookup_token(const Graph& graph, const std::string& address) {
    auto found = graph.token_index.find(address);
    if (found == graph.token_index.end()) {
        throw std::runtime_error("pool uses a token missing from the snapshot: " + address);
    }
    return found->second;
}

}  // namespace

Graph build_graph(const Snapshot& snapshot, const WethAmount& min_weth) {
    Graph graph;
    graph.num_tokens = static_cast<int>(snapshot.tokens.size());
    graph.num_pools = 0;
    for (int i = 0; i < graph.num_tokens; ++i) {
        graph.token_index[snapshot.tokens[i].address] = i;
    }

    // Pass 1: which pools are kept, and how many edges leave each token.
    std::vector<int> kept_pools;
    std::vector<int> out_degree(graph.num_tokens, 0);
    for (int p = 0; p < static_cast<int>(snapshot.pools.size()); ++p) {
        const Pool& pool = snapshot.pools[p];
        if (!weth_at_least(pool.value_weth, min_weth)) {
            continue;
        }
        kept_pools.push_back(p);
        out_degree[lookup_token(graph, pool.token0)] += 1;
        out_degree[lookup_token(graph, pool.token1)] += 1;
    }
    graph.num_pools = static_cast<int>(kept_pools.size());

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
    for (int p : kept_pools) {
        const Pool& pool = snapshot.pools[p];
        int token0 = lookup_token(graph, pool.token0);
        int token1 = lookup_token(graph, pool.token1);

        int forward = next_slot[token0];
        next_slot[token0] += 1;
        graph.targets[forward] = token1;
        graph.weights[forward] = edge_weight(pool.reserve0, pool.reserve1, pool.fee_bps);
        graph.pool_ids[forward] = p;
        graph.dirs[forward] = 0;

        int backward = next_slot[token1];
        next_slot[token1] += 1;
        graph.targets[backward] = token0;
        graph.weights[backward] = edge_weight(pool.reserve1, pool.reserve0, pool.fee_bps);
        graph.pool_ids[backward] = p;
        graph.dirs[backward] = 1;
    }
    return graph;
}

int num_edges(const Graph& graph) {
    return graph.offsets[graph.num_tokens];
}
