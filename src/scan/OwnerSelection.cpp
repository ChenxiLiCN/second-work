#include "scan/OwnerSelection.h"
#include <algorithm>
#include <limits>

namespace hinscan {
using Count = std::uint64_t;

OwnerSelection::OwnerSelection(const FactorIndex& index,const NeighborhoodMask& masks,PilotStats& stats)
    : index_(index), masks_(masks), stats_(stats) {
    stats_.limit=std::clamp<Count>(index.stats().half_path_incidences/8,4096,262144);
}

bool OwnerSelection::bucket(VertexId w, Count& result) {
    const auto known=counts_.find(w);
    if (known!=counts_.end()) {
        result=known->second;
        return true;
    }
    const auto& members=index_.posting(w);
    // At least one member read and one length check per member. Leave the
    // remaining budget for smaller tables when this one cannot fit.
    if (members.size()>(stats_.limit-stats_.work)/2 || counts_.size()>=4096)
        return false;
    Count total=0;
    for (auto x:members) {
        if (stats_.work==stats_.limit) return false;
        ++stats_.work;
        bool owns=true;
        for (auto other:index_.witnesses(x)) {
            if (stats_.work==stats_.limit) return false;
            ++stats_.work;
            const auto size=index_.posting(other).size();
            if (size>members.size() || (size==members.size() && other<w)) {
                owns=false;
                break;
            }
        }
        total+=owns;
    }
    counts_.emplace(w,total);
    ++stats_.buckets;
    result=total;
    return true;
}

void OwnerSelection::inspect(VertexId u,VertexId v,Count t) {
    ++stats_.queries;
    if (t<=2) return;
    // An already decisive mask cannot provide evidence for the owner array,
    // even if the pilot has exhausted its incidence budget. Fixed 1024-bit
    // masks do not consult the shared-table count.
    const Count a=index_.degree(u),b=index_.degree(v);
    MaskStats ignored;
    if (masks_.upper(u,v,a,b,1,ignored)<t) return;
    const auto& left=index_.witnesses(u);
    const auto& right=index_.witnesses(v);
    if (left.size()+right.size()>stats_.limit-stats_.work) {
        ++stats_.incomplete;
        return;
    }
    stats_.work+=left.size()+right.size();
    Count shared=0,missing=0;
    auto it=left.begin();
    for (auto w:right) {
        while (it!=left.end() && *it<w) ++it;
        const Count length=index_.posting(w).size();
        if (it!=left.end() && *it==w) {
            ++shared;
            if (length>=t) return;
        } else missing+=length-1;
    }
    if (shared==left.size() || shared==right.size() || missing<=b-t) return;
    ++stats_.viable;

    // Sorted union counts each disjoint bucket exactly once. A partial sum
    // can already prove a hit, but a partial bucket is never cached.
    Count united=0,common=0;
    std::size_t i=0,j=0;
    bool complete=true;
    constexpr auto end=std::numeric_limits<VertexId>::max();
    while (i<left.size() || j<right.size()) {
        const auto x=i<left.size() ? left[i] : end;
        const auto y=j<right.size() ? right[j] : end;
        if (x<=y) ++i;
        if (y<=x) ++j;
        Count mass=0;
        if (!bucket(std::min(x,y),mass)) {
            complete=false;
            continue;
        }
        united+=mass;
        if (x==y) common+=mass;
        if (common>=t) { ++stats_.accepts; return; }
        if (united>a+b-t) { ++stats_.rejects; return; }
    }
    if (!complete) ++stats_.incomplete;
}

bool OwnerSelection::enable() const {
    const Count possible=stats_.accepts+stats_.rejects+stats_.incomplete;
    // Disable only if even assigning every unknown pair to the owner
    // proof cannot meet the policy. This never decides a clustering edge.
    return possible>=2 && possible*32>=stats_.queries;
}

} // namespace hinscan
