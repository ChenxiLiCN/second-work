#pragma once

#include "index/FactorIndex.h"
#include <array>

namespace hinscan {

enum class MaskMode { Off, Fixed64, Fixed256, Fixed1024, Adaptive, Partition };

struct MaskStats {
    std::uint64_t rows0=0, rows64=0, rows256=0, rows1024=0;
    std::uint64_t data_bytes=0, meta_bytes=0, partition_bytes=0;
    std::uint64_t build_words=0, build_entries=0, partition_updates=0;
    std::uint64_t tests=0, skipped=0, mixed=0, read_words=0;
    std::uint64_t rejects=0, qualify_rejects=0, connect_rejects=0, border_rejects=0;
    double build_ms=0;
};

// Online only. A missing row never implies an empty neighborhood.
class NeighborhoodMask {
public:
    void build(const FactorIndex&, const SimilarityThreshold&, const std::vector<VertexId>& order,
               MaskMode, MaskStats&);
    // Adjacent, distinct endpoints. Supply one if the shared count is unknown.
    std::uint64_t upper(VertexId u, VertexId v, std::uint64_t du, std::uint64_t dv,
                        std::uint64_t shared, MaskStats& stats) const;
    static unsigned width(std::uint64_t degree, const SimilarityThreshold&);
    static unsigned posting_occupancy(const std::vector<VertexId>& posting);
    // Read-only view for the A7 opportunity audit, valid until this mask is destroyed.
    const std::uint64_t* fixed1024_words(VertexId v) const {
        return fixed_==16 ? words_.data()+start(v) : nullptr;
    }

private:
    struct Partition {
        std::array<std::uint32_t,4> raw{};
        std::array<std::uint16_t,4> occupied{};
    };
    std::size_t start(VertexId v) const {
        return fixed_ ? static_cast<std::size_t>(v)*fixed_ : offsets_[v];
    }
    unsigned size(VertexId v) const {
        return fixed_ ? fixed_ : static_cast<unsigned>(offsets_[v+1]-offsets_[v]);
    }
    unsigned fixed_=0;
    std::vector<std::size_t> offsets_;
    std::vector<std::uint64_t> words_;
    std::vector<std::uint16_t> occupied_;
    std::vector<Partition> parts_;
};

} // namespace hinscan
