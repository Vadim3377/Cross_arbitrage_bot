// Found cycles in flat arrays, shared by every solver.
//
// Cycle i is the edge ids edges[offsets[i] .. offsets[i+1]-1], in hop order,
// with weight sum sum_w[i]. Edge ids index the Graph's CSR arrays, so pool,
// direction and target of each hop are one array read away. No cycle owns a
// vector: adding a cycle appends to three arrays, which keeps the hot path
// free of allocations once capacity is reserved.
//
//   offsets: [0, 3, 5, 9, ...]    size num_cycles + 1
//   edges:   [e e e | e e | e e e e | ...]
//   sum_w:   [s0, s1, s2, ...]
//
// count_only: add_cycle only counts (found and negative), stores nothing.
// That is how --count-only times enumeration without any output cost.
//
// sum_w CONTRACT, for every solver (dfs, pruned, bf, dp) and the Python
// oracle: sum_w is the cycle's edge weights added one at a time, left to
// right in hop order from the start token, starting from 0.0:
//
//   sum_w = ((0.0 + w[hop 1]) + w[hop 2]) + ... + w[hop n]
//
// Floating-point addition is not associative, so this fixed order is what
// makes the same cycle get the same double from every solver; the tests
// compare sum_w for exact equality. A Bellman-Ford cycle that does not pass
// through the start token is summed from its own first token (its smallest
// token index, see bellman_ford.hpp).
//
// negative_only: only cycles with sum_w < 0 are kept (stored, or counted in
// num_kept). Every cycle is still counted in num_found.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "graph.hpp"
#include "snapshot.hpp"

struct CycleStore {
    bool count_only = false;
    bool negative_only = false;
    std::int64_t num_found = 0;
    std::int64_t num_negative = 0;
    std::int64_t num_kept = 0;          // cycles that pass negative_only
    std::int64_t num_kept_edges = 0;    // their total hops
    // Search effort, filled by the two DFS solvers only:
    std::int64_t nodes_visited = 0;     // calls of the recursive step
    std::int64_t branches_cut = 0;      // descents the pruned DFS refused
    std::vector<int> offsets{0};
    std::vector<int> edges;
    std::vector<double> sum_w;
    // Optional, one per cycle: 1 if the walk is a simple cycle. Only the
    // hop-bounded DP fills it (its walks may repeat tokens); empty otherwise.
    std::vector<char> simple;
};

// Forget all cycles but keep the allocated capacity.
void clear_store(CycleStore& store);

// Make room for this many cycles and edges in total, so filling the store
// does not reallocate.
void reserve_store(CycleStore& store, std::int64_t num_cycles, std::int64_t num_edges);

// Record one cycle: path_edges followed by closing_edge. closing_edge < 0
// means the cycle is path_edges alone.
void add_cycle(CycleStore& store, const std::vector<int>& path_edges, int closing_edge, double sum_w);

int store_size(const CycleStore& store);

int cycle_hops(const CycleStore& store, int cycle);

// Indices 0..n-1 ordered by (number of hops, pools, dirs): the order the
// oracle uses. The store itself is not moved.
std::vector<int> canonical_order(const CycleStore& store, const Graph& graph);

// JSON array in the oracle's format, cycles in the given order:
// [{"pools", "dirs", "tokens", "sum_w"}, ...], tokens as addresses starting
// at the first hop's source. If the store has simple flags, each record also
// gets "simple": true/false.
std::string cycles_to_json(const CycleStore& store, const std::vector<int>& order,
                           const Graph& graph, const Snapshot& snapshot);

void write_text_file(const std::string& text, const std::string& path);
