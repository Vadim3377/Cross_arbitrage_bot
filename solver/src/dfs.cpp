#include "dfs.hpp"

namespace {

// Everything the recursion needs, passed by reference instead of globals.
struct DfsState {
    const Graph& graph;
    int start;
    int max_hops;
    std::vector<char> on_path;     // token already visited on the current path
    std::vector<int> path_edges;   // edge ids from S to the current token
    CycleStore& out;
};

// path_sum is the weight of path_edges, added as cycles.hpp requires.
void extend(DfsState& state, int token, double path_sum) {
    const Graph& graph = state.graph;
    state.out.nodes_visited += 1;
    for (int edge = graph.offsets[token]; edge < graph.offsets[token + 1]; ++edge) {
        int target = graph.targets[edge];
        if (pool_on_path(graph, state.path_edges, graph.pool_ids[edge])) {
            continue;
        }
        int hops = static_cast<int>(state.path_edges.size()) + 1;
        double sum = path_sum + graph.weights[edge];
        if (target == state.start) {
            if (hops >= 2) {
                add_cycle(state.out, state.path_edges, edge, sum);
            }
            continue;
        }
        if (state.on_path[target] || hops >= state.max_hops) {
            continue;
        }
        state.path_edges.push_back(edge);
        state.on_path[target] = 1;
        extend(state, target, sum);
        state.on_path[target] = 0;
        state.path_edges.pop_back();
    }
}

}  // namespace

// A pool joins exactly two tokens. With no repeated tokens a pool can only
// reappear in a 2-hop cycle, but the check is cheap and keeps the rule plain.
bool pool_on_path(const Graph& graph, const std::vector<int>& path_edges, int pool) {
    for (int edge : path_edges) {
        if (graph.pool_ids[edge] == pool) {
            return true;
        }
    }
    return false;
}

void enumerate_cycles(const Graph& graph, int start, int max_hops, CycleStore& out) {
    DfsState state{graph, start, max_hops, std::vector<char>(graph.num_tokens, 0), {}, out};
    state.path_edges.reserve(max_hops);
    state.on_path[start] = 1;
    extend(state, start, 0.0);
}
