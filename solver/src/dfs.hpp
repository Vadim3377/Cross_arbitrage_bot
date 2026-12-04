// Exhaustive depth-first enumeration of cycles through one start token.
//
// Same definition as oracle/brute.py: every simple cycle S -> ... -> S with
// 2..max_hops edges, no repeated token (except returning to S), no pool used
// twice, and the two directions of a loop counted separately.
#pragma once

#include <vector>

#include "cycles.hpp"
#include "graph.hpp"

// Appends every such cycle to out (or only counts them if out.count_only).
// sum_w is accumulated hop by hop from 0.0, left to right, exactly like the
// oracle, so both produce the same doubles.
void enumerate_cycles(const Graph& graph, int start, int max_hops, CycleStore& out);

// True if a pool already used by one of path_edges.
bool pool_on_path(const Graph& graph, const std::vector<int>& path_edges, int pool);
