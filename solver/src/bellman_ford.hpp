// Negative-cycle detection with Bellman-Ford in its queue form (SPFA).
//
// Shortest distances from the start token are relaxed edge by edge. Each
// vertex remembers the edge that last lowered its distance (its predecessor)
// and how many edges that shortest walk has. A shortest walk among V tokens
// has at most V-1 edges, so a walk of V edges proves a negative cycle is
// reachable from the start: it repeats a token, and following predecessor
// pointers back from that vertex ends up going round the cycle.
//
// When that happens the search stops and every cycle in the predecessor
// graph is recovered. Each one is a simple cycle (no repeated token), but
// unlike the DFS it may not pass through the start token and may be longer
// than k hops. Cycles are rotated to begin at the start token when they
// contain it, otherwise at their smallest token index.
//
// Not exhaustive: it reports the negative cycles the predecessor graph holds
// at detection time, not all of them. No cycle is reachable -> none reported.
#pragma once

#include "cycles.hpp"
#include "graph.hpp"

// Appends each recovered cycle whose weight sum (re-added left to right from
// 0.0 after rotation) is below zero.
void find_negative_cycles_bf(const Graph& graph, int start, CycleStore& out);

// Of the cycles in store, how many contain the start token and have at most
// max_hops edges: the ones the DFS would also enumerate at that k.
int count_through_start(const CycleStore& store, const Graph& graph, int start, int max_hops);
