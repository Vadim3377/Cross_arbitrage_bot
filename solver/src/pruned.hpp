// Pruned depth-first search: the plain DFS (dfs.hpp) restricted to negative
// cycles, cutting every branch that provably cannot close below zero.
//
// See pruned.cpp for how and why the cut is safe.
#pragma once

#include <vector>

#include "cycles.hpp"
#include "graph.hpp"

// best_back[h * V + v]: minimum weight of any walk from v to start using at
// most h edges (+infinity if none), for h = 0..k. O(k * E).
std::vector<double> compute_best_back(const Graph& graph, int start, int k);

// Exactly the plain DFS's cycles with sum_w < 0, sums per cycles.hpp.

void pruned_dfs(const Graph& graph, int start, int k, const std::vector<double>& best_back,
                CycleStore& output);
