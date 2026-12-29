#pragma once
// Private to diagnose_v3a11. Only 'exceptions' and 'stack' are algorithm state.
// The backend ledger is diagnostic data and never guides a vote.
#include "scan/OrderedScan.h"
#include <algorithm>
#include <array>
#include <limits>
#include <stdexcept>

namespace hinscan {

struct DeferredAudit {
    using U=std::uint64_t;
    using Id=VertexId;
    static constexpr Id empty=std::numeric_limits<Id>::max();
    enum Mode { Fixed, Noncore, All, Lazy, Pending };
    inline static thread_local DeferredAudit* current=nullptr;
    const Mode mode;
    struct Waiting { Id v; U required,slack,max_missing; };
    std::array<Waiting,3> stack{};
    unsigned top=0;
    bool allow=false,held=false;
    std::vector<std::array<Id,3>> exceptions;
    U queued=0,released=0,discard_nn=0,retained=0,transferred=0;
    U late_nn=0,same_label=0,late_check=0,late_yes=0,late_backend=0;
    U left_rows=0,peak_slots=0,qualify_activations=0,qualify_generated=0;
    U qualify_streams=0,qualify_stream_entries=0;
    struct Request {
        U key,prefix,stream;
        OrderedPhase phase;
        bool yes;
        bool operator<(const Request& other) const { return key<other.key; }
    };
    std::vector<Request> ledger;
#ifdef HINSCAN_A12_AUDIT
    U records=0;
#endif
    U prefix=0,stream=0;
    static void check(bool ok,const char* why) {
        if (!ok) throw std::logic_error(why);
    }
    DeferredAudit(Mode arm,std::size_t n,std::size_t reserve):mode(arm) {
        check(!current,"nested deferred audit");
        if (arm!=Fixed) exceptions.resize(n,{empty,empty,empty});
        ledger.reserve(reserve);
        current=this;
    }
    ~DeferredAudit() {current=nullptr;}
    DeferredAudit(const DeferredAudit&)=delete;
    DeferredAudit& operator=(const DeferredAudit&)=delete;

    void begin(bool core,bool noncore,U lower) {
        const bool eligible=mode==All || mode==Lazy || (mode==Noncore && noncore)
                            || (mode==Pending && !core);
        held=false;
        allow=eligible && lower+top+1<5;
    }
    void push(Id v,U t,const QualificationEvidence& p) {
        check(top<stack.size() && p.use_budget,"invalid deferred request");
        stack[top++]={v,t,p.slack,p.max_missing};
        ++queued;
        held=true;
        peak_slots=std::max<U>(peak_slots,top);
    }
    bool take(Id prior,Id next) {
        if (mode==Fixed) return false;
        for (Id& x:exceptions[prior]) if (x==next) {
            x=empty;
            ++transferred;
            return true;
        }
        return false;
    }
    void record(Id u,Id v,OrderedPhase phase,bool yes,const ExactNeighborhoodCacheStats& c) {
#ifdef HINSCAN_A12_AUDIT
        // Do not retain an O(requests) ledger for the pressure experiments.
        (void)u; (void)v; (void)phase; (void)yes;
        ++records;
#else
        const U key=(U(std::min(u,v))<<32)|std::max(u,v);
        ledger.push_back({key,c.witness_entries_read-prefix,c.streaming_posting_entries-stream,phase,yes});
#endif
        prefix=c.witness_entries_read;
        stream=c.streaming_posting_entries;
    }
    void close_qualification(const ExactNeighborhoodCacheStats& c) {
        qualify_activations=c.activation_calls;
        qualify_generated=c.posting_entries;
        qualify_streams=c.streaming_checks;
        qualify_stream_entries=c.streaming_posting_entries;
        check(!top && queued==released+discard_nn+retained,"unbalanced deferrals");
    }
    void verify(const OrderedStats& stats,const PscanOnFliStats& result) {
        check(retained==transferred+late_nn+same_label+late_check,"unresolved cross-row records");
        check(!stats.spilled_rows && peak_slots<=3,"slot overflow");
#ifdef HINSCAN_A12_AUDIT
        check(records==result.exact_similarity_checks && prefix==result.adaptive_cache.witness_entries_read
#else
        check(ledger.size()==result.exact_similarity_checks && prefix==result.adaptive_cache.witness_entries_read
#endif
              && stream==result.adaptive_cache.streaming_posting_entries,"missing backend record");
        std::sort(ledger.begin(),ledger.end());
        for (std::size_t i=1;i<ledger.size();++i)
            check(ledger[i-1].key!=ledger[i].key,"duplicate backend pair");
    }
};
} // namespace hinscan
