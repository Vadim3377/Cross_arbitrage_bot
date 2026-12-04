// Pruned depth-first search: the plain DFS (dfs.hpp) restricted to negative
// cycles, cutting every branch that provably cannot close below zero.
//
// See pruned.cpp for how and why the cut is safe.
#pragma once

#include <vector>

#include "cycles.hpp"
#include "graph.hpp"

// Lower bounds on the cost of getting back to start, stored only for the
// tokens that have at least one edge in the filtered graph. A snapshot lists
// every token, but a filter can leave a few hundred of tens of thousands
// connected; a table over all of them would cost more than the search.
//
//   row[v]  compact index of token v, or -1 if v has no edge (and is not
//           start); size graph.num_tokens
//   table   (k + 1) * num_rows doubles: table[h * num_rows + row[v]] is the
//           minimum weight of any walk from v to start using at most h
//           edges, +infinity if there is none
struct BestBack {
    int num_rows = 0;
    std::vector<int> row;
    std::vector<double> table;
};

// O(V + k * E'), E' the edges of the filtered graph.
BestBack compute_best_back(const Graph& graph, int start, int k);

// best_back[h][v] by global token index; +infinity for a token without
// edges (no walk can leave it).
double best_back_at(const BestBack& best_back, int h, int v);

// Exactly the plain DFS's cycles with sum_w < 0, sums per cycles.hpp.
void pruned_dfs(const Graph& graph, int start, int k, const BestBack& best_back,
                CycleStore& output);
