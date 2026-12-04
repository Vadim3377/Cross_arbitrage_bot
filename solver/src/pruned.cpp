// Pruned DFS: the plain DFS (dfs.cpp) restricted to negative cycles, with
// every branch cut that provably cannot close below zero.
//
// Two steps, both inside the timed enumeration span (main.cpp, "pruned"):
//
//   1. compute_best_back: for every token v and every hop budget h, a lower
//      bound on the weight still needed to get from v back to start.
//   2. pruned_dfs: the plain DFS, but before stepping to a token it asks
//      "can the path so far plus the cheapest way home still be negative?"
//      and skips the whole subtree when the answer is no.
//
// What checks it (tests/test_solvers.py): its output must equal the plain-DFS
// cycles with sum_w < 0, cycle for cycle with bit-identical sum_w, on the dev
// snapshot for k = 2, 3, 4 and on 200 seeded random graphs.

#include "pruned.hpp"

#include <limits>

#include "dfs.hpp"

namespace {

const double INF = std::numeric_limits<double>::infinity();

// A branch is cut only if its bound exceeds zero by more than this. Why not
// cut at exactly 0: the bound and a cycle's own sum_w add the same weights in
// different orders (best_back adds from the end of the walk, sum_w from the
// start), so the two can differ in the last bits. Erring by 1e-12 towards
// exploring means rounding can only cost a little extra search, never a
// missed cycle. The value comes from the task specification.
const double PRUNE_TOLERANCE = 1e-12;

// Index of best_back[h][row] in the flat table, row being a compact index.
std::size_t back_index(int h, int row, int num_rows) {
    return static_cast<std::size_t>(h) * num_rows + row;
}

// Step 1a: which tokens get a row. Only tokens with at least one outgoing
// edge, plus start: a token with no way out can never get back to start, so
// its bound is +infinity at every h and needs no storage. Rows are numbered
// in token order.
void assign_rows(const Graph& graph, int start, BestBack& best_back) {
    best_back.row.assign(graph.num_tokens, -1);
    best_back.num_rows = 0;
    for (int u = 0; u < graph.num_tokens; ++u) {
        bool has_edges = graph.offsets[u + 1] > graph.offsets[u];
        if (has_edges || u == start) {
            best_back.row[u] = best_back.num_rows;
            best_back.num_rows += 1;
        }
    }
}

// Everything the recursion needs, passed by reference instead of globals.
// Same fields as the plain DFS, plus the bound table.
struct PrunedState {
    const Graph& graph;
    int start;
    int max_hops;
    const BestBack& best_back;
    std::vector<char> on_path;     // token already visited on the current path
    std::vector<int> path_edges;   // edge ids from start to the current token
    CycleStore& out;
};

// Step 2's test. A path that has reached `token` with weight `sum` after
// `hops` edges may use at most max_hops - hops more edges to return. Every
// way to finish is a simple path from `token` to start within that budget,
// and every such path is also a walk, so its weight is at least
// best_back[remaining][token] (a minimum over walks is <= any one of them).
// If even sum + that minimum is not negative, no cycle below can be.
bool cannot_close_negative(const PrunedState& state, int token, int hops, double sum) {
    int remaining = state.max_hops - hops;
    double bound = best_back_at(state.best_back, remaining, token);
    return sum + bound > PRUNE_TOLERANCE;
}

// One step of the search from `token`, reached with weight path_sum.
// Same rules and same summation order as extend() in dfs.cpp; the only
// differences are that only negative cycles are recorded and that a
// descent is skipped when the bound says it is hopeless.
void extend_pruned(PrunedState& state, int token, double path_sum) {
    const Graph& graph = state.graph;
    state.out.nodes_visited += 1;
    for (int edge = graph.offsets[token]; edge < graph.offsets[token + 1]; ++edge) {
        int target = graph.targets[edge];

        // Rule: no pool twice (as in the plain DFS).
        if (pool_on_path(graph, state.path_edges, graph.pool_ids[edge])) {
            continue;
        }

        // Add this hop to the running sum: left to right from 0.0, the
        // cycles.hpp contract, so sum_w matches the plain DFS bit for bit.
        int hops = static_cast<int>(state.path_edges.size()) + 1;
        double sum = path_sum + graph.weights[edge];

        // Closing hop: a cycle of at least 2 edges, kept only if negative.
        if (target == state.start) {
            if (hops >= 2 && sum < 0.0) {
                add_cycle(state.out, state.path_edges, edge, sum);
            }
            continue;
        }

        // Rules: no token twice, and no room left to come back.
        if (state.on_path[target] || hops >= state.max_hops) {
            continue;
        }

        // Pruning: skip the whole subtree under target if it cannot hold a
        // negative cycle. Counted so the report can show how much was cut.
        if (cannot_close_negative(state, target, hops, sum)) {
            state.out.branches_cut += 1;
            continue;
        }

        // Descend, then undo, exactly as the plain DFS does.
        state.path_edges.push_back(edge);
        state.on_path[target] = 1;
        extend_pruned(state, target, sum);
        state.on_path[target] = 0;
        state.path_edges.pop_back();
    }
}

}  // namespace

// Step 1: lower bounds on the cost of getting back to start.
//
//   best_back[h][v] = minimum weight of any walk from v to start using
//                     AT MOST h edges; +infinity if there is none.
//
// "Walk": tokens and pools may repeat. That makes the bound easy to compute
// and still safe: every simple path is a walk, so the minimum over walks is
// never above the weight of the path the DFS will actually take.
//
// Stored only for tokens with outgoing edges (assign_rows), so the cost
// follows the filtered graph, not the size of the snapshot's token list.
// Rows are filled from the same edges in the same CSR order as a table over
// every token would be, so each bound is the same double.
BestBack compute_best_back(const Graph& graph, int start, int k) {
    BestBack best_back;
    assign_rows(graph, start, best_back);
    int num_rows = best_back.num_rows;
    best_back.table.assign(static_cast<std::size_t>(k + 1) * num_rows, INF);

    // The tokens that own a row, in row order: the only ones the loop visits.
    std::vector<int> token_of_row;
    token_of_row.reserve(num_rows);
    for (int u = 0; u < graph.num_tokens; ++u) {
        if (best_back.row[u] >= 0) {
            token_of_row.push_back(u);
        }
    }

    // h = 0: with no edges you are home only if you are already at start.
    best_back.table[back_index(0, best_back.row[start], num_rows)] = 0.0;

    for (int h = 1; h <= k; ++h) {
        for (int row = 0; row < num_rows; ++row) {
            int u = token_of_row[row];
            // "At most h edges" includes "at most h - 1": start from the
            // previous row, so the bound never gets worse as h grows.
            double best = best_back.table[back_index(h - 1, row, num_rows)];

            // Or take one edge u -> t first and then the best way home from
            // t with one edge fewer. The CSR arrays list exactly the edges
            // leaving u, so no reverse graph is needed: one pass over the
            // filtered graph's edges per h, O(k * E') in total.
            for (int edge = graph.offsets[u]; edge < graph.offsets[u + 1]; ++edge) {
                int t_row = best_back.row[graph.targets[edge]];
                // A target with no row has no way out: +infinity, skip it.
                if (t_row < 0) {
                    continue;
                }
                double via_t = graph.weights[edge] + best_back.table[back_index(h - 1, t_row, num_rows)];
                if (via_t < best) {
                    best = via_t;
                }
            }
            best_back.table[back_index(h, row, num_rows)] = best;
        }
    }
    return best_back;
}

double best_back_at(const BestBack& best_back, int h, int v) {
    int row = best_back.row[v];
    if (row < 0) {
        return INF;
    }
    return best_back.table[back_index(h, row, best_back.num_rows)];
}

// Step 2: negative cycles through start, pruned by best_back.
//
// Output: exactly the cycles enumerate_cycles (dfs.cpp) finds for the same
// graph, start and k whose sum_w < 0, one add_cycle call each.
void pruned_dfs(const Graph& graph, int start, int k, const BestBack& best_back,
                CycleStore& output) {
    PrunedState state{graph, start, k, best_back, std::vector<char>(graph.num_tokens, 0), {}, output};
    state.path_edges.reserve(k);
    state.on_path[start] = 1;
    extend_pruned(state, start, 0.0);
}
