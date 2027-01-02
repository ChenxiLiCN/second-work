#pragma once
// A16 experimental build cache. Source order and the final edge stream
// remain unchanged. Rows are immutable after first use.
#include "index/A13Certificate.h"

namespace hinscan::a13 {
class A16RowCache {
    __extension__ using Wide=unsigned __int128;
    using Key=std::uint16_t;
    using Dense=Row<true>;
    enum class Route { Direct, Restore, Locate, Binary, Index };
    static constexpr Id Ready=Id{1}<<31, Ranked=Id{1}<<30, Mask=Ranked-1;
    struct Entry {Id start=0,n=0;};
    static_assert(sizeof(Entry)==8);
    struct Profile {
        Id freq=0;
        U words=0,short_probes=0,compact=0,indexed=0;
    };
    struct Option {Id j;bool rank;Wide gain;U size;};
    const Layout& l;
    const std::vector<U>& cost;
    CacheMode mode;
    CacheStats& stats;
    U segments;
    std::unique_ptr<Entry[]> entries;
    std::unique_ptr<U[]> values,descriptors;
    std::unique_ptr<Id[]> keys32,starts;
    std::unique_ptr<Key[]> keys16,position;

    static U binary_cost(Id z,U q) {
        return U(2)*(32-__builtin_clz(z))*q;
    }
    static U compact_cost(Id z,U q) {
        return std::min({U(28)*z,4*(U(z)+q),binary_cost(z,q)});
    }
    static bool better(const Option& a,const Option& b) {
        const Wide lhs=a.gain*b.size,rhs=b.gain*a.size;
        if (lhs!=rhs) return lhs>rhs;
        if (a.rank!=b.rank) return !a.rank;
        return a.j<b.j;
    }
    // Count each external (block,j) once. Never charge a hit to the first
    // use, even if the transposed enumeration sees a later block first.
    std::vector<Profile> profile(const std::vector<Id>& rank,const std::vector<Id>& cells) {
        const auto n=rank.size();
        std::vector<Profile> result(n);
        const auto blocks=(n+63)/64;
        std::vector<Id> stamp(blocks,none),touched;
        std::vector<U> q(blocks);
        Dense row(l.domain());
        Work ignored;
        for (Id j=0;j<n;++j) {
            Id first=none;
            touched.clear();
            row.expand(l,j,ignored);
            row.each(l,[&](Id i) {
                if (i>=j) return;
                const Id b=rank[i]/64;
                if (b==rank[j]/64 || contained(l.c.factors(i),l.c.factors(j))) return;
                if (stamp[b]!=j) {
                    stamp[b]=j;
                    q[b]=0;
                    touched.push_back(b);
                    first=std::min(first,b);
                }
                if (cells[i]<cells[j]) q[b]+=cells[i];
            });
            auto& r=result[j];
            r.freq=Id(touched.size());
            stats.requests+=r.freq;
            stats.requested_items+=cost[j]*r.freq;
            for (Id b:touched) if (b!=first && q[b]) {
                const U overhead=compact_cost(cells[j],q[b]);
                r.words+=cells[j];
                r.short_probes+=q[b];
                r.compact+=overhead;
                r.indexed+=std::min(overhead,8*q[b]);
            }
        }
        return result;
    }

    void choose(const std::vector<Id>& z,const std::vector<Profile>& profiles,U budget) {
        const U n=z.size(),meta=n*sizeof(Entry),extra=8*segments+sizeof(Id);
        const bool classic=mode==CacheMode::Classic;
        const bool adjust=mode==CacheMode::Benefit;
        const U scratch=2*l.domain();
        std::vector<Option> options;
        std::vector<unsigned char> chosen(n);
        for (Id j=0;j<n;++j) {
            const auto& r=profiles[j];
            if (r.freq<2) continue;
            const Wide benefit=Wide(r.freq-1)*cost[j];
            if (!adjust) {
                options.push_back({j,false,benefit,12ULL*z[j]});
                continue;
            }
            const U size=10ULL*z[j];
            const Wide gross=benefit*12,fill=22ULL*z[j];
            const Wide plain=fill+r.compact,full=fill+r.indexed+extra;
            if (gross>plain) options.push_back({j,false,gross-plain,size});
            if (full>=plain || gross<=full) continue;
            // Upper concave envelope of {skip, compact, indexed}. If
            // upgrading has lower density, the compact offer is visited first.
            if (gross>plain && (plain-full)*size<=(gross-plain)*extra)
                options.push_back({j,true,plain-full,extra});
            else options.push_back({j,true,gross-full,size+extra});
        }
        std::sort(options.begin(),options.end(),better);
        U remaining=budget-meta-(adjust?scratch:0);
        for (auto& x:options) {
            if (chosen[x.j]==2 || (!x.rank && chosen[x.j])) continue;
            if (adjust && x.rank && x.size==extra && !chosen[x.j]) continue;
            if (x.size>remaining) continue;
            remaining-=x.size;
            chosen[x.j]=x.rank?2:1;
        }
        U count=0,ranked=0;
        for (Id j=0;j<n;++j) if (chosen[j]) {
            count+=z[j];
            ranked+=chosen[j]==2;
        }
        U bytes=meta+(classic?12:10)*count;
        if (mode==CacheMode::Rank || mode==CacheMode::Adaptive || adjust) {
            if (bytes+scratch<=budget) {
                position=std::make_unique<Key[]>(l.domain());
                bytes+=scratch;
            }
        }
        if (mode==CacheMode::Rank) {
            // Same selected IDs as Classic. Each descriptor upgrade costs
            // exactly the same bytes including the packed row start.
            std::vector<Id> eligible;
            for (Id j=0;j<n;++j) if (chosen[j] && profiles[j].words) eligible.push_back(j);
            std::sort(eligible.begin(),eligible.end(),[&](Id i,Id j) {
                return profiles[i].words!=profiles[j].words ?
                       profiles[i].words>profiles[j].words : i<j;
            });
            ranked=std::min<U>(eligible.size(),(budget-bytes)/extra);
            for (U i=0;i<ranked;++i) chosen[eligible[i]]=2;
        }
        stats.bytes=bytes+ranked*extra;
        stats.ranked=ranked;
        check(stats.bytes<=budget && count<Ranked,"cache capacity exceeded");
        // All columns use separate allocations, with no per-row alignment gaps.
        entries=std::make_unique<Entry[]>(n);
        values.reset(new U[count]);
        if (classic) keys32.reset(new Id[count]);
        else keys16.reset(new Key[count]);
        starts.reset(new Id[ranked]);
        descriptors=std::make_unique<U[]>(ranked*segments);
        Id off=0,rid=0;
        U fingerprint=14695981039346656037ULL;
        for (Id j=0;j<n;++j) if (chosen[j]) {
            auto& e=entries[j];
            e.n=z[j];
            e.start=off;
            if (chosen[j]==2) {
                starts[rid]=off;
                e.start=Ranked|rid++;
            }
            off+=e.n;
            ++stats.rows;
            fingerprint=(fingerprint^j)*1099511628211ULL;
            stats.expected_hits+=profiles[j].freq-1;
            stats.expected_items+=U(profiles[j].freq-1)*cost[j];
            stats.expected_short+=profiles[j].short_probes;
            stats.expected_words+=profiles[j].words;
        }
        stats.selection=fingerprint;
        check(off==count && rid==ranked,"row allocation mismatch");
    }

    Id offset(Entry e) const {
        return e.start&Ranked?starts[e.start&Mask]:e.start&Mask;
    }
    Route route(Entry e,U q) const {
        if (!q) return Route::Direct;
        if (mode==CacheMode::Classic || mode==CacheMode::Compact) return Route::Restore;
        if ((e.start&Ranked) && (mode==CacheMode::Rank || 8*q<=compact_cost(e.n,q)))
            return Route::Index;
        const U restore=28ULL*e.n,binary=binary_cost(e.n,q);
        const U loc=position?4*(U(e.n)+q):std::numeric_limits<U>::max();
        if (binary<std::min(loc,restore)) return Route::Binary;
        return loc<restore?Route::Locate:Route::Restore;
    }

public:
    A16RowCache(const Layout& layout,const std::vector<Id>& rank,const std::vector<U>& costs,
                const std::vector<Id>& cells,CacheMode requested,U budget,CacheStats& s)
        :l(layout),cost(costs),mode(requested),stats(s),segments((l.domain()+47)/48) {
        const auto start=Clock::now();
        check(budget>0 && budget<=(1ULL<<30),"cache budget must be in (0,1 GiB]");
        if (l.domain()>std::numeric_limits<Key>::max() && mode!=CacheMode::Classic) {
            mode=CacheMode::Classic;
            stats.fallback=true;
        }
        check(budget>=8*rank.size()+(mode==CacheMode::Benefit?2*l.domain():0),
              "cache budget smaller than metadata");
        auto p=profile(rank,cells);
        choose(cells,p,budget);
        stats.plan_ms=ms(start);
    }

    bool hit(Id j) const {return entries[j].start&Ready;}
    void fill(Id j,Dense& row) {
        auto& e=entries[j];
        if (!e.n) return;
        const auto start=Clock::now();
        check(!hit(j) && e.n==row.active.size(),"wrong cache fill");
        const Id off=offset(e);
        // Sorting a scratch row changes neither its contents nor class order.
        std::sort(row.active.begin(),row.active.end());
        U* desc=(e.start&Ranked)?descriptors.get()+segments*(e.start&Mask):nullptr;
        for (Id p=0;p<e.n;++p) {
            const Id k=row.active[p];
            if (keys32) keys32[off+p]=k;
            else keys16[off+p]=Key(k);
            values[off+p]=row.data[k];
            if (desc) desc[k/48]|=U{1}<<(k%48);
        }
        if (desc) {
            U prefix=0;
            for (U i=0;i<segments;++i) {
                const U word=desc[i];
                desc[i]=word|(prefix<<48);
                prefix+=weight(word);
            }
            check(prefix==e.n,"bad cache rank");
        }
        e.start|=Ready;
        stats.insert_words+=e.n;
        stats.fill_ms+=ms(start);
    }

    void intersect(Id j,const RequestMask<64>& needs,const std::vector<Dense>& left,Dense& slot,
                   std::array<U,64>& scores,Work& work) {
        const auto e=entries[j];
        const auto off=offset(e);
        const U* vals=values.get()+off;
        const Key* keys=keys16?keys16.get()+off:nullptr;
        const Id* wide=keys32?keys32.get()+off:nullptr;
        U q=0;
        needs.each([&](unsigned i){
            const U size=left[i].active.size();
            if (size<e.n) q+=size;
        });
        ++stats.hits;
        stats.items+=cost[j];
        stats.short_probes+=q;
        const Route type=route(e,q);
        auto coord=[&](Id p)->Id{return wide?wide[p]:keys[p];};
        switch (type) {
        case Route::Direct: ++stats.direct;break;
        case Route::Binary: ++stats.binary;break;
        case Route::Index: ++stats.indexed;break;
        case Route::Locate:
            ++stats.locator;
            stats.locator_words+=e.n;
            for (Id p=0;p<e.n;++p) position[keys[p]]=Key(p);
            break;
        case Route::Restore:
            ++stats.restore;
            stats.restore_words+=e.n;
            for (Id k:slot.active) slot.data[k]=0;
            slot.active.clear();
            for (Id p=0;p<e.n;++p) slot.data[coord(p)]=vals[p];
            break;
        }
        needs.each([&](unsigned i) {
            const auto& row=left[i];
            U common=0;
            work.probes+=std::min<U>(e.n,row.active.size());
            if (row.active.size()>=e.n) {
                for (Id p=0;p<e.n;++p) {
                    const Id k=coord(p);
                    common+=weight(vals[p]&row.data[k])*l.mass[k];
                }
            } else if (type==Route::Index) {
                const U* desc=descriptors.get()+segments*(e.start&Mask);
                for (Id k:row.active) {
                    const U word=desc[k/48],bit=U{1}<<(k%48);
                    if (word&bit) {
                        const U p=(word>>48)+weight(word&(bit-1));
                        common+=weight(row.data[k]&vals[p])*l.mass[k];
                    }
                }
            } else if (type==Route::Locate) {
                for (Id k:row.active) {
                    const Id p=position[k];
                    if (p<e.n && keys[p]==k) common+=weight(row.data[k]&vals[p])*l.mass[k];
                }
            } else if (type==Route::Binary) {
                for (Id k:row.active) {
                    Id lo=0,hi=e.n;
                    while (lo<hi) {
                        Id p=lo+(hi-lo)/2;
                        if (keys[p]==k) {
                            common+=weight(row.data[k]&vals[p])*l.mass[k];
                            break;
                        }
                        if (keys[p]<k) lo=p+1;
                        else hi=p;
                    }
                }
            } else {
                for (Id k:row.active) common+=weight(row.data[k]&slot.data[k])*l.mass[k];
            }
            scores[i]=common;
        });
        if (type==Route::Restore)
            for (Id p=0;p<e.n;++p) slot.data[coord(p)]=0;
    }

    void verify(const Work& work) const {
        check(stats.hits==stats.expected_hits && stats.items==stats.expected_items &&
              stats.short_probes==stats.expected_short && work.rights+stats.hits==stats.requests &&
              work.right_items+stats.items==stats.requested_items,"A16 demand mismatch");
        check(stats.hits==stats.direct+stats.restore+stats.binary+stats.locator+stats.indexed,
              "A16 route mismatch");
    }
};
} // namespace hinscan::a13
