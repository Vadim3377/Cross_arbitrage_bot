#include "hop_dp.hpp"

#include <limits>

namespace {

const double INF = std::numeric_limits<double>::infinity();
const int NO_EDGE = -1;

// Flat tables indexed [h * num_tokens + v].
struct DpTables {
    int num_tokens;
    std::vector<double> dp;
    std::vector<int> parent_edge;   // edge that set dp[h][v]
    std::vector<int> parent_token;  // its source token
};

DpTables fill_tables(const Graph& graph, int start, int k) {
    int n = graph.num_tokens;
    std::size_t size = static_cast<std::size_t>(k + 1) * n;
    DpTables tables{n, std::vector<double>(size, INF), std::vector<int>(size, NO_EDGE),
                    std::vector<int>(size, NO_EDGE)};
    tables.dp[start] = 0.0;
    for (int h = 1; h <= k; ++h) {
        const double* previous = &tables.dp[static_cast<std::size_t>(h - 1) * n];
        std::size_t row = static_cast<std::size_t>(h) * n;
        for (int u = 0; u < n; ++u) {
            if (previous[u] == INF) {
                continue;
            }
            for (int edge = graph.offsets[u]; edge < graph.offsets[u + 1]; ++edge) {
                int v = graph.targets[edge];
                double candidate = previous[u] + graph.weights[edge];
                if (candidate < tables.dp[row + v]) {
                    tables.dp[row + v] = candidate;
                    tables.parent_edge[row + v] = edge;
                    tables.parent_token[row + v] = u;
                }
            }
        }
    }
    return tables;
}

// The h edges of the walk ending at start after h hops, in forward order.
std::vector<int> recover_walk(const DpTables& tables, int start, int h) {
    std::vector<int> walk(h, NO_EDGE);
    int v = start;
    for (int level = h; level >= 1; --level) {
        std::size_t index = static_cast<std::size_t>(level) * tables.num_tokens + v;
        walk[level - 1] = tables.parent_edge[index];
        v = tables.parent_token[index];
    }
    return walk;
}

}  // namespace

bool is_simple_cycle(const Graph& graph, const std::vector<int>& walk, int start) {
    if (walk.size() < 2) {
        return false;
    }
    std::vector<char> seen_token(graph.num_tokens, 0);
    for (std::size_t i = 0; i + 1 < walk.size(); ++i) {
        int token = graph.targets[walk[i]];
        if (token == start || seen_token[token]) {
            return false;
        }
        seen_token[token] = 1;
    }
    for (std::size_t i = 0; i < walk.size(); ++i) {
        for (std::size_t j = i + 1; j < walk.size(); ++j) {
            if (graph.pool_ids[walk[i]] == graph.pool_ids[walk[j]]) {
                return false;
            }
        }
    }
    return true;
}

void hop_dp_cycles(const Graph& graph, int start, int k, CycleStore& out) {
    DpTables tables = fill_tables(graph, start, k);
    for (int h = 1; h <= k; ++h) {
        if (!(tables.dp[static_cast<std::size_t>(h) * tables.num_tokens + start] < 0.0)) {
            continue;
        }
        std::vector<int> walk = recover_walk(tables, start, h);
        double sum = 0.0;
        for (int edge : walk) {
            sum += graph.weights[edge];
        }
        add_cycle(out, walk, -1, sum);
        if (!out.count_only) {
            out.simple.push_back(static_cast<char>(is_simple_cycle(graph, walk, start)));
        }
    }
}

int count_simple(const CycleStore& store) {
    int count = 0;
    for (char flag : store.simple) {
        if (flag) {
            count += 1;
        }
    }
    return count;
}
