#pragma once

#include "scan/NeighborhoodMask.h"
#include <unordered_map>

namespace hinscan {

struct PilotStats {
    std::uint64_t sources=0, queries=0, viable=0, accepts=0, rejects=0;
    std::uint64_t work=0, limit=0, incomplete=0, buckets=0;
    bool enabled=false;
    double ms=0;
};

// Only used before qualification. Never supplies an answer to the scheduler.
class OwnerSelection {
public:
    static constexpr unsigned sample_size=128;
    OwnerSelection(const FactorIndex&,const NeighborhoodMask&,PilotStats&);
    void inspect(VertexId u, VertexId v, std::uint64_t required);
    bool enable() const;
private:
    const FactorIndex& index_;
    const NeighborhoodMask& masks_;
    PilotStats& stats_;
    std::unordered_map<VertexId,std::uint64_t> counts_;
    bool bucket(VertexId w,std::uint64_t& result);
};

} // namespace hinscan
