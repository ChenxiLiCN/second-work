#pragma once
#include "index/A13Layout.h"
#include "scan/PscanOnFli.h"

namespace hinscan::a13 {
struct Edge { Id u,v,common; };
static_assert(sizeof(Edge)==12);

struct BuildStats {
    U pairs=0,containment=0,protected_edges=0,residual=0,forest=0,batches=0,sorted=0;
    U probes=0,rights=0,classes=0,original_edges=0;
    double classes_ms=0,layout_ms=0,degrees_ms=0,scoring_ms=0,forest_ms=0,pack_ms=0;
};
struct QueryStats {
    U active_edges=0;
    double votes_ms=0,connect_ms=0,border_ms=0,roles_ms=0;
};

struct Certificate {
    std::string path;
    Id maximum=0;
    std::vector<Id> of,size,degree;
    std::vector<Edge> edges;
    // Only nontrivial original witness postings, with length prefixes.
    std::vector<Id> roles;
    static Certificate build(const FactorIndex&,const std::string&,Id,Mode,BuildStats&,U pair_limit=0);
    void save(const fs::path&) const;
    static Certificate load(const fs::path&);
    PscanOnFliResult query(const SimilarityThreshold&,Id,QueryStats&) const;
};
} // namespace hinscan::a13
