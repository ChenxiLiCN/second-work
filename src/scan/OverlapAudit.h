#pragma once
#ifndef HINSCAN_A9_AUDIT
#error OverlapAudit belongs only to diagnose_v3a9
#endif
#include "scan/ExactNeighborhoodCache.h"

namespace hinscan {
class OverlapAudit {
public:
    // The standalone diagnostic runs exactly one graph and one query.
    static OverlapAudit& get(const FactorIndex& index);
    void activated(VertexId original,VertexId canonical,bool generated);
    void streamed(bool all_distinct);
    void observe(const QualificationEvidence&,VertexId right,VertexId canonical,
                 std::uint64_t required,bool answer,const std::vector<std::uint64_t>& active,
                 const ExactNeighborhoodCacheStats& before,const ExactNeighborhoodCacheStats& after);
    void report(const std::filesystem::path& directory);
private:
    struct Impl;
    explicit OverlapAudit(const FactorIndex& index);
    std::unique_ptr<Impl> state_;
};
} // namespace hinscan
