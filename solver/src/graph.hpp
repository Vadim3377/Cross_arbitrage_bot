// Token graph in compressed sparse row (CSR) form.
//
// Tokens are vertices 0..num_tokens-1 (their position in snapshot.tokens).
// Each kept pool gives two directed edges, one per swap direction.
//
// All edges live in flat parallel arrays, grouped by source token:
//
//   offsets:  [0, 3, 3, 7, ...]        size num_tokens + 1
//   edge e:   targets[e], weights[e], pool_ids[e], dirs[e]
//
// The edges leaving token u are e = offsets[u] .. offsets[u+1]-1. Looking
// up a token's neighbours is two array reads, and the edges a DFS walks are
// next to each other in memory, which is why CSR beats a vector of vectors.
#pragma once

#include <string>
#include <unordered_map>
#include <vector>

#include "snapshot.hpp"

struct Graph {
    int num_tokens;
    int num_pools;                                // pools with at least one kept edge
    std::unordered_map<std::string, int> token_index;  // address -> vertex
    std::vector<int> offsets;
    std::vector<int> targets;
    std::vector<double> weights;
    std::vector<int> pool_ids;                    // index into snapshot.pools
    std::vector<int> dirs;                        // 0: token0->token1, 1: token1->token0
};

// w = -ln(gamma * R_out / R_in), gamma = 1 - fee_bps / 10000. A cycle whose
// weights sum below zero multiplies money by more than one (at marginal size).
double edge_weight(double reserve_in, double reserve_out, int fee_bps);

// Build the graph from pools worth at least min_weth, keeping each swap
// direction only if its 1% depth is at least min_depth.
Graph build_graph(const Snapshot& snapshot, const WethAmount& min_weth, const WethAmount& min_depth);

int num_edges(const Graph& graph);

// Source token of every edge: the u with offsets[u] <= e < offsets[u+1].
// CSR stores only targets; solvers that walk edges backwards need this.
std::vector<int> edge_sources(const Graph& graph);
