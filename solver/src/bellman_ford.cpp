#include "bellman_ford.hpp"

#include <algorithm>
#include <deque>
#include <limits>
#include <vector>

namespace {

const double INF = std::numeric_limits<double>::infinity();
const int NO_EDGE = -1;

struct SpfaResult {
    bool negative_cycle;
    std::vector<int> pred_edge;  // per token: edge that last lowered its distance
};

// Queue-based Bellman-Ford from start. Stops as soon as some shortest walk
// reaches num_tokens edges (proof of a negative cycle), or when no distance
// can be lowered any more (no negative cycle reachable from start).
SpfaResult run_spfa(const Graph& graph, int start) {
    int num_tokens = graph.num_tokens;
    std::vector<double> dist(num_tokens, INF);
    std::vector<int> walk_edges(num_tokens, 0);
    std::vector<char> in_queue(num_tokens, 0);
    SpfaResult result{false, std::vector<int>(num_tokens, NO_EDGE)};

    std::deque<int> queue;
    dist[start] = 0.0;
    queue.push_back(start);
    in_queue[start] = 1;
    while (!queue.empty()) {
        int u = queue.front();
        queue.pop_front();
        in_queue[u] = 0;
        for (int edge = graph.offsets[u]; edge < graph.offsets[u + 1]; ++edge) {
            int v = graph.targets[edge];
            double candidate = dist[u] + graph.weights[edge];
            if (!(candidate < dist[v])) {
                continue;
            }
            dist[v] = candidate;
            result.pred_edge[v] = edge;
            walk_edges[v] = walk_edges[u] + 1;
            if (walk_edges[v] >= num_tokens) {
                result.negative_cycle = true;
                return result;
            }
            if (!in_queue[v]) {
                queue.push_back(v);
                in_queue[v] = 1;
            }
        }
    }
    return result;
}

// The token one predecessor step back from v, or -1 if v has none.
int pred_token(const std::vector<int>& pred_edge, const std::vector<int>& sources, int v) {
    if (pred_edge[v] == NO_EDGE) {
        return -1;
    }
    return sources[pred_edge[v]];
}

// Edges of the predecessor cycle through token on_cycle, in forward order.
std::vector<int> cycle_edges_from(const std::vector<int>& pred_edge, const std::vector<int>& sources,
                                  int on_cycle) {
    std::vector<int> backwards;
    int v = on_cycle;
    do {
        backwards.push_back(pred_edge[v]);
        v = sources[pred_edge[v]];
    } while (v != on_cycle);
    std::reverse(backwards.begin(), backwards.end());
    return backwards;
}

// Rotate so the first edge leaves start if the cycle contains it, otherwise
// so it leaves the smallest token index: one fixed form per cycle.
void rotate_cycle(std::vector<int>& edges, const std::vector<int>& sources, int start) {
    int first = 0;
    for (int i = 0; i < static_cast<int>(edges.size()); ++i) {
        if (sources[edges[i]] == start) {
            first = i;
            break;
        }
        if (sources[edges[i]] < sources[edges[first]]) {
            first = i;
        }
    }
    std::rotate(edges.begin(), edges.begin() + first, edges.end());
}

double sum_left_to_right(const Graph& graph, const std::vector<int>& edges) {
    double sum = 0.0;
    for (int edge : edges) {
        sum += graph.weights[edge];
    }
    return sum;
}

// Every vertex has at most one predecessor, so the predecessor graph is a
// set of chains and cycles. Walking back from each unvisited token and
// stamping it with the walk's id finds every cycle exactly once: a walk that
// meets its own stamp has closed a new cycle; one that meets an older stamp
// or a token without predecessor has not.
void collect_pred_cycles(const Graph& graph, const std::vector<int>& pred_edge, int start,
                         CycleStore& out) {
    std::vector<int> sources = edge_sources(graph);
    std::vector<int> stamp(graph.num_tokens, 0);
    for (int origin = 0; origin < graph.num_tokens; ++origin) {
        int walk_id = origin + 1;
        int v = origin;
        while (v != -1 && stamp[v] == 0) {
            stamp[v] = walk_id;
            v = pred_token(pred_edge, sources, v);
        }
        if (v == -1 || stamp[v] != walk_id) {
            continue;
        }
        std::vector<int> edges = cycle_edges_from(pred_edge, sources, v);
        rotate_cycle(edges, sources, start);
        double sum = sum_left_to_right(graph, edges);
        if (sum < 0.0) {
            add_cycle(out, edges, -1, sum);
        }
    }
}

}  // namespace

void find_negative_cycles_bf(const Graph& graph, int start, CycleStore& out) {
    SpfaResult result = run_spfa(graph, start);
    if (!result.negative_cycle) {
        return;
    }
    collect_pred_cycles(graph, result.pred_edge, start, out);
}

int count_through_start(const CycleStore& store, const Graph& graph, int start, int max_hops) {
    int count = 0;
    for (int cycle = 0; cycle < store_size(store); ++cycle) {
        int last_edge = store.edges[store.offsets[cycle + 1] - 1];
        if (graph.targets[last_edge] == start && cycle_hops(store, cycle) <= max_hops) {
            count += 1;
        }
    }
    return count;
}
