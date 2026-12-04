// Pruned DFS: STUBS. The two bodies below are left for the author to write.
//
// How they are used (solver/src/main.cpp, command "pruned"): both run inside
// the timed enumeration span, best_back first:
//
//   std::vector<double> best_back = compute_best_back(graph, start, k);
//   pruned_dfs(graph, start, k, best_back, store);
//
// What checks them (tests/test_solvers.py): the output of "solver pruned"
// must equal the plain-DFS cycles with sum_w < 0, cycle for cycle (pools,
// dirs, tokens, and bit-identical sum_w), on the dev snapshot for k = 2, 3, 4 and
// on 200 seeded random graphs. Those tests skip while either stub throws.

#include "pruned.hpp"

#include <stdexcept>

// Lower bounds on the cost of getting back to start.
//
// Returns a flat array of (k + 1) * V doubles, V = graph.num_tokens:
//
//   best_back[h * V + v] = minimum weight of any walk from v to start
//                          using at most h edges; +infinity if none exists.
//   best_back[0 * V + start] = 0; best_back[0 * V + v] = +infinity, v != start.
//
// "Walk": tokens and pools may repeat, so this is a lower bound on what any
// simple cycle can still add, never an over-estimate. "At most h edges": the
// entry for h is no larger than the entry for h - 1 at the same v.
//
// Edges are directed: a walk from v to start follows graph edges u -> w from
// v onwards, i.e. it is computed by relaxing edges backwards from start.
// graph.weights are the edge weights; edge_sources(graph) (graph.hpp) gives
// each edge's source token.
//
// Inputs: graph built by build_graph, start a valid vertex, k >= 2.
std::vector<double> compute_best_back(const Graph& graph, int start, int k) {
    (void)graph;
    (void)start;
    (void)k;
    throw std::runtime_error("not implemented");
}

// Negative cycles through start, pruned by best_back.
//
// Output: exactly the cycles enumerate_cycles (dfs.cpp) finds for the same
// graph, start and k whose sum_w < 0, and no others. Same definition: 2..k
// edges, no token repeated except start at both ends, no pool used twice
// (pool_on_path in dfs.hpp checks this), both loop directions counted.
//
// Output format: one add_cycle(output, path_edges, closing_edge, sum_w) call
// per cycle (cycles.hpp), path_edges being the edge ids from start in hop
// order. sum_w must follow the contract in cycles.hpp (left to right from
// 0.0, as the plain DFS does), so the doubles match bit for bit. Cycle order
// does not matter: the
// caller sorts canonically. add_cycle already honours output.count_only.
//
// Pruning: at token v, reached from start with path weight s after d edges,
// any completion adds at least best_back[(k - d) * V + v]. If that sum
// cannot be negative, no cycle below this branch can be either.
//
// Floating point: s + best_back[...] is added in a different order than the
// cycle's own sum_w, so the two can round differently. A cut that relies on
// the bound being exactly >= 0 could drop a cycle whose sum_w is a hair
// below zero; the equality tests will catch that if it happens.
//
// best_back: the array compute_best_back(graph, start, k) returned.
void pruned_dfs(const Graph& graph, int start, int k, const std::vector<double>& best_back,
                CycleStore& output) {
    (void)graph;
    (void)start;
    (void)k;
    (void)best_back;
    (void)output;
    throw std::runtime_error("not implemented");
}
