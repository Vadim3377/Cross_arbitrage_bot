// Pruned depth-first search: the plain DFS (dfs.hpp) restricted to negative
// cycles, cutting every branch that provably cannot close below zero.
//
// Both functions are stubs to be written by hand; until then they throw
// std::runtime_error("not implemented") and the tests that need them skip.
// See pruned.cpp for the full contracts.
#pragma once

#include <vector>

#include "cycles.hpp"
#include "graph.hpp"

std::vector<double> compute_best_back(const Graph& graph, int start, int k);

void pruned_dfs(const Graph& graph, int start, int k, const std::vector<double>& best_back,
                CycleStore& output);
