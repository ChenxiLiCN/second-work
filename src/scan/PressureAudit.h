#pragma once
#include "scan/ExactNeighborhoodCache.h"
#include <algorithm>
#include <array>
#include <stdexcept>

namespace hinscan {
// Only built in diagnose_v3a12. Cache admission and streaming always use the
// original pressure flag. The experiment varies only witness prefix eligibility.
struct PressureAudit {
    using U=std::uint64_t;
    enum Policy { Original, Force, Evict, Credit };
    static inline thread_local PressureAudit* current=nullptr;
    struct Bin {
        U calls=0,first=0,first_hits=0,first_misses=0,first_evictions=0;
        U resident=0,enabled=0,decided=0,reads=0,full=0,stream=0,generated=0,units=0;
        U right_hits=0,right_misses=0;
    };
    Bin bins[2][4]{};
    const Policy policy;
    U calls=0,transitions=0,first_pressure=0,longest_blocked=0,blocked=0;
    U generation=0,credit=0,earned=0,spent=0,extra=0;
    bool previous=false,invalid=false;
    explicit PressureAudit(Policy p):policy(p) {
        if (current) throw std::logic_error("nested pressure audit");
        current=this;
    }
    ~PressureAudit() {current=nullptr;}
    PressureAudit(const PressureAudit&)=delete;

    struct Visit {
        PressureAudit& p;
        const ExactNeighborhoodCacheStats& c;
        Bin& bin;
        const bool qualified,pressure;
        const U limit,reads,stream,generated,units,full,hits,misses;
        bool enable;
        Visit(const ExactNeighborhoodCacheStats& stats,bool qualification,bool resident,
              bool original,U bound)
            :p(*current),c(stats),
             bin(p.bins[qualification?0:1][2*(c.evictions>=1024)+(c.misses>c.hits/4)]),
             qualified(qualification),pressure(original),limit(bound),
             reads(c.witness_entries_read),stream(c.streaming_posting_entries),
             generated(c.posting_entries),units(c.intersection_units),
             full(c.list_checks+c.bitmap_checks+c.streaming_checks),
             hits(c.hits),misses(c.misses),enable(original) {
            if (p.generation!=c.activation_calls) {
                p.generation=c.activation_calls;
                p.credit=0;
            }
            ++p.calls;
            if (p.calls>1 && p.previous!=original) ++p.transitions;
            p.previous=original;
            if (original && !p.first_pressure) p.first_pressure=p.calls;
            if (c.evictions>=1024 && !original) {
                ++p.blocked;
                p.longest_blocked=std::max(p.longest_blocked,p.blocked);
            } else p.blocked=0;
            if (!bin.calls++) {
                bin.first=p.calls;
                bin.first_hits=c.hits;
                bin.first_misses=c.misses;
                bin.first_evictions=c.evictions;
            }
            bin.resident+=resident;
            if (p.policy==Force || (p.policy==Evict && c.evictions>=1024)) enable=true;
            if (p.policy==Credit && qualified && limit<=p.credit) enable=true;
            bin.enabled+=enable;
            p.extra+=enable && !original;
        }
        ~Visit() {
            const U checked=c.list_checks+c.bitmap_checks+c.streaming_checks-full;
            const U cost=c.witness_entries_read-reads;
            const U generated_delta=c.posting_entries-generated;
            const U units_delta=c.intersection_units-units;
            bin.full+=checked;
            bin.decided+=enable && !checked;
            bin.reads+=cost;
            bin.stream+=c.streaming_posting_entries-stream;
            bin.generated+=generated_delta;
            bin.units+=units_delta;
            bin.right_hits+=c.hits-hits;
            bin.right_misses+=c.misses-misses;
            if (c.hits-hits+c.misses-misses!=checked) p.invalid=true;
            if (checked>1 || (!enable && (!checked || cost))) p.invalid=true;
            if (p.policy!=Credit || !qualified || pressure) return;
            // Never spend future work. Only right-side fallback operations
            // after entry can replenish the credit of this active source.
            if (enable) {
                if (cost>limit || cost>p.credit) {p.invalid=true;return;}
                p.credit-=cost;
                p.spent+=cost;
            }
            p.earned+=generated_delta+units_delta;
            p.credit+=generated_delta+units_delta;
        }
    };
};
} // namespace hinscan
