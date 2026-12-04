// Exhaustive depth-first enumeration of cycles through one start token.
//
// Same definition as oracle/brute.py: every simple cycle S -> ... -> S with
// 2..max_hops edges, no repeated token (except returning to S), no pool used
// twice, and the two directions of a loop counted separately.
#pragma once

#include <string>
#include <vector>

#include "graph.hpp"
#include "snapshot.hpp"

struct Cycle {
    std::vector<int> pools;   // index into snapshot.pools, in hop order
    std::vector<int> dirs;    // 0: token0->token1, 1: token1->token0
    std::vector<int> tokens;  // vertices visited, starting and ending at S
    double sum_w;
};

std::vector<Cycle> enumerate_cycles(const Graph& graph, int start, int max_hops);

// Sort by (number of hops, pools, dirs): the order the oracle uses.
void sort_canonical(std::vector<Cycle>& cycles);

int count_negative(const std::vector<Cycle>& cycles);

// Same JSON format as the oracle: [{"pools", "dirs", "tokens", "sum_w"}, ...]
void write_cycles_json(const std::vector<Cycle>& cycles, const Snapshot& snapshot,
                       const std::string& path);
