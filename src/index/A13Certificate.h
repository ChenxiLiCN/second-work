#pragma once
#include "index/A13Layout.h"
#include "scan/PscanOnFli.h"

namespace hinscan::a13 {
struct Edge { Id u,v,common; };
static_assert(sizeof(Edge)==12);

enum class BuildOrder { Original, Grouped, GroupedCost, Auto };
enum class CacheMode { Off, Classic, Compact, Adaptive, Rank, Benefit };
struct CacheStats {
    U bytes=0,rows=0,ranked=0,hits=0,items=0,insert_words=0,restore_words=0;
    U direct=0,binary=0,locator=0,restore=0,indexed=0,short_probes=0;
    U expected_hits=0,expected_items=0,expected_short=0,expected_words=0,locator_words=0;
    U selection=0,requests=0,requested_items=0;
    double plan_ms=0,fill_ms=0;
    bool fallback=false;
};
struct Estimate {
    U builds=0,items=0;
};
struct BuildStats {
    U pairs=0,containment=0,protected_edges=0,residual=0,forest=0,batches=0,sorted=0;
    U probes=0,rights=0,classes=0,original_edges=0;
    double classes_ms=0,layout_ms=0,degrees_ms=0,scoring_ms=0,forest_ms=0,pack_ms=0;
    double plan_ms=0,left_ms=0,contains_ms=0,right_ms=0,intersection_ms=0,top_ms=0;
    U right_items=0,external=0,local_pairs=0,common_sum=0;
    std::array<Estimate,4> estimates{};
    unsigned selected=0,width=WIDTH;
    U scratch_bytes=0;
    CacheStats cache;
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
    static Certificate build(const FactorIndex&,const std::string&,Id,Mode,BuildStats&,
                             U pair_limit=0,BuildOrder order=BuildOrder::Original,unsigned width=WIDTH,
                             CacheMode cache=CacheMode::Off,U budget=64ULL<<20);
    void save(const fs::path&) const;
    static Certificate load(const fs::path&);
    // Both A14 operations require a complete top-list + residual forest build.
    void shrink(Id target,BuildStats&);
    bool covers(Id mu,bool extend=false) const {
        return mu>=2 && U(mu)<=U(maximum)+U(extend);
    }
    PscanOnFliResult query(const SimilarityThreshold&,Id,QueryStats&,bool extend=false) const;
};
} // namespace hinscan::a13
