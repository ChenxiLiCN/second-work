#pragma once

#include "scan/PscanOnFli.h"
#include "scan/QueryProfile.h"
#include <algorithm>
#include <numeric>

namespace hinscan::detail {

class DisjointSet {
public:
    explicit DisjointSet(std::size_t size) : parent_(size), rank_(size, 0) {
        std::iota(parent_.begin(), parent_.end(), 0);
    }

    VertexId find(VertexId vertex) {
        HIN_PROFILE_SCOPE(Find);
        return find_impl(vertex);
    }

private:
    VertexId find_impl(VertexId vertex) {
        if (parent_[vertex] != vertex) {
            parent_[vertex] = find_impl(parent_[vertex]);
        }
        return parent_[vertex];
    }

public:
    void unite(VertexId left, VertexId right) {
        HIN_PROFILE_SCOPE(Unite);
        left = find_impl(left);
        right = find_impl(right);
        if (left == right) {
            return;
        }
        if (rank_[left] < rank_[right]) {
            std::swap(left, right);
        }
        parent_[right] = left;
        if (rank_[left] == rank_[right]) {
            ++rank_[left];
        }
    }

private:
    std::vector<VertexId> parent_;
    std::vector<std::uint8_t> rank_;
};

// other_mu counts neighbors other than the vertex itself.
inline auto connected_prefix_end(const FactorIndex& index, const SimilarityThreshold& threshold,
                                 const std::vector<VertexId>& posting, std::uint64_t other_mu) {
    if (posting.size() <= other_mu) return posting.begin();
    const auto a = index.degree(posting[other_mu - 1]);
    const auto b = index.degree(posting[other_mu]);
    const auto partner = threshold.certifies_common(posting.size(), a, b) ? a : b;
    return std::partition_point(posting.begin(), posting.end(), [&](VertexId v) {
        return threshold.certifies_common(posting.size(), index.degree(v), partner);
    });
}

void assign_roles(const FactorIndex& index, PscanOnFliResult& result, PscanOnFliStats& stats);

}  // namespace hinscan::detail
