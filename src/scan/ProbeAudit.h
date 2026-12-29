#pragma once
#include "scan/ExactNeighborhoodCache.h"

namespace hinscan {
// Only diagnose_v3a10 installs a listener. The base mask and earlier tests
// always run first, keeping the population of observed pairs fixed.
struct ProbeAudit {
    inline static thread_local ProbeAudit* current=nullptr;
    virtual bool filter(VertexId u,VertexId v,std::uint64_t t,std::uint64_t largest,
                        std::uint64_t upper,const std::vector<VertexId>& tags,bool& answer)=0;
    virtual void record(VertexId u,VertexId v,bool answer,const ExactNeighborhoodCacheStats& cache)=0;
    virtual ~ProbeAudit()=default;
};
} // namespace hinscan
