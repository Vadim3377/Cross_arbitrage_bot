// Hop-bounded dynamic programme: cheapest closed walk of exactly h edges.
//
//   dp[0][start] = 0, dp[0][v] = +inf for every other v
//   dp[h][v]     = min over edges u->v of dp[h-1][u] + w(u->v)
//
// for h = 1..k, over flat arrays of (k+1) * V entries. dp[h][start] < 0
// means some closed walk start -> ... -> start of exactly h edges has
// negative weight. The walk is recovered from the edge that set each entry.
//
// A walk is not always a cycle the DFS would count: it may visit a token
// twice (two short loops glued together) or use a pool twice. Each walk is
// flagged "simple" when it is a cycle by the DFS definition: h >= 2, no
// token repeated except start at both ends, no pool used twice.
//
// At most one walk per h is reported: the cheapest. Not exhaustive.
#pragma once

#include <vector>

#include "cycles.hpp"
#include "graph.hpp"

// Appends, for each h in 1..k with dp[h][start] < 0, the recovered walk,
// with sum_w re-added left to right from 0.0 and its simple flag in
// out.simple (unless out.count_only).
void hop_dp_cycles(const Graph& graph, int start, int k, CycleStore& out);

// The DFS definition of a cycle, applied to a closed walk from start.
bool is_simple_cycle(const Graph& graph, const std::vector<int>& walk, int start);

int count_simple(const CycleStore& store);
