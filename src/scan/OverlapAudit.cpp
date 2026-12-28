// A9 qualification audit. The production cache answers every decision. Shadows
// replay only the witness-prefix path, without changing eviction or scheduling.
#include "scan/OverlapAudit.h"
#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <limits>
#include <numeric>
#include <stdexcept>

namespace hinscan {
namespace {
using Id=VertexId;
using U=std::uint64_t;
constexpr Id none=std::numeric_limits<Id>::max();
constexpr unsigned Src=1,Right=2,Stream=4;
enum Path { Base,Counts,Skip,Lazy,RightOnly,PlusStream,Paths };
enum Arm { Fixed,CountOnly,Zero,Id1,Id2,Id4,Id8,Exact,Lazy0,Lazy4,Right4,Stream4,Arms };
constexpr const char* names[]={"fixed","counts","skip0","ids1","ids2","ids4","ids8",
                               "exact","lazy0","lazy4","right4","stream4"};
constexpr unsigned limits[]={0,0,0,1,2,4,8,0,0,4,4,4};
void require(bool condition,const char* message) {
    if (!condition) throw std::logic_error(message);
}
bool bit(const std::vector<U>& a,Id x) {return (a[x>>6]>>(x&63))&1;}
U sub(U a,U b) {return a>b ? a-b : 0;}
unsigned band(U n) {
    return n<=2 ? unsigned(n) : n<=4 ? 3 : n<=8 ? 4 : n<=16 ? 5 : n<=64 ? 6 : 7;
}
struct Cell { Id added=0; std::size_t start=0; };
struct Row {
    std::size_t at=0;
    U volume=0,requests=0,streams=0,fall=0,stream_entries=0;
    Id owner=none;
    unsigned ready=0;
};
struct Column {
    Id w;
    std::array<Id,Paths> cursor{};
    std::vector<Id> misses; // cumulative at each 32-item boundary
    explicit Column(Id id):w(id){}
};
struct Pending {
    Id pos;
    U lo,hi,hits,len;
};
struct Verdict {
    U prefix=0, probes=0;
    bool decided=false, yes=false;
    void set(bool value) {decided=true; yes=value;}
};
struct Work {
    U requests=0,eligible=0,initial=0,prefix=0,full=0,stream=0,entries=0,probes=0;
    U built=0,fields=0,ids=0,build_entries=0,extra=0;
    void charge(bool ready,bool init,const Verdict& v,bool fallback,bool streaming,U scanned) {
        ++requests;
        eligible+=ready;
        initial+=init;
        prefix+=v.prefix;
        probes+=v.probes;
        if (fallback && !v.decided) {
            ++full;
            stream+=streaming;
            entries+=scanned;
        }
    }
};
struct Histogram {U entries=0,added=0,duplicate=0,shorter=0;};
struct Reuse {
    U rows=0,requests=0,fall=0,streams=0,entries=0;
};
} // namespace

struct OverlapAudit::Impl {
    const FactorIndex& index;
    std::vector<Row> rows;
    std::vector<Cell> cells;
    std::vector<Id> ids,seen,order,slot;
    std::vector<Column> columns;
    std::vector<Pending> pending;
    std::vector<Id> exact_added;
    std::array<Work,Arms> totals{},cross{};
    std::array<Histogram,8> histogram{};
    std::array<Reuse,8> reuse{};
    Id active_id=none,activated_raw=none;
    bool generated=false,distinct=false;
    U prefix_calls=0,stream_complete=0,stream_distinct=0,stream_partial=0,stream_rows=0;
    U stream_again=0,again_entries=0,raw_work=0,replay_entries=0,all_cells=0;
    U first_stream_tail=0,first_partial=0,repeat_tail=0,repeat_partial=0;
    U peak_targets=0,stream_hot=0,stream_hot_entries=0;
    U levels_cold=0,source_opps=0,right_opps=0,stream_opps=0;
    U shared_reuses=0,skipped_zero=0,unbounded_rebuilds=0,unbounded_reads=0;
    U short_counts[4]{}, short_total=0;
    Id stamp=0;

    explicit Impl(const FactorIndex& f):index(f),rows(f.vertex_count()),seen(rows.size()),
        slot(f.center_count(),none) {
        cells.reserve(f.stats().half_path_incidences);
        for (Id j=0;j<rows.size();++j) build(j);
    }
    void new_epoch() {
        if (++stamp==0) {std::fill(seen.begin(),seen.end(),0);stamp=1;}
    }
    void prioritize(Id v) {
        const auto& ws=index.witnesses(v);
        order.resize(ws.size());
        std::iota(order.begin(),order.end(),Id{0});
        std::sort(order.begin(),order.end(),[&](Id a,Id b){
            const auto x=index.posting(ws[a]).size(),y=index.posting(ws[b]).size();
            return x!=y ? x>y : ws[a]<ws[b];
        });
    }
    void build(Id v) {
        const auto& ws=index.witnesses(v);
        Row& r=rows[v];
        r.at=cells.size();
        cells.resize(r.at+ws.size());
        if (ws.empty()) return;
        prioritize(v);
        r.owner=ws[order.front()];
        new_epoch();
        U degree=1;
        for (Id i:order) {
            const auto& posting=index.posting(ws[i]);
            auto& cell=cells[r.at+i];
            std::array<Id,8> fresh{},old{};
            Id b=0,o=0;
            for (Id x:posting) {
                if (x==v) continue;
                if (seen[x]==stamp) {
                    if (o<old.size()) old[o]=x;
                    ++o;
                } else {
                    seen[x]=stamp;
                    if (b<fresh.size()) fresh[b]=x;
                    ++b;
                }
            }
            require(U(b)+o+1==posting.size(),"missing candidate in posting");
            cell.added=b;
            cell.start=ids.size();
            const auto small=std::min(b,o);
            const auto& side=b<=o ? fresh : old;
            if (small<=8) ids.insert(ids.end(),side.begin(),side.begin()+small);
            for (unsigned k=0;k<4;++k) if (small<=(1U<<k)) short_counts[k]+=small;
            short_total+=small;
            ++histogram[band(b)].added;
            ++histogram[band(o)].duplicate;
            ++histogram[band(small)].shorter;
            ++histogram[band(posting.size())].entries;
            r.volume+=posting.size();
            degree+=b;
        }
        require(degree==index.degree(v),"delta row degree mismatch");
        raw_work+=r.volume;
        all_cells+=ws.size();
        for (unsigned arm=CountOnly;arm<=Exact;++arm) account_build(v,arm);
    }
    void account_build(Id v,unsigned arm) {
        Work& s=totals[arm];
        const Row& r=rows[v];
        const auto& ws=index.witnesses(v);
        ++s.built;
        s.fields+=sub(ws.size(),2);
        // Additional posting entries in a separate eager construction. The
        // first and last counts are implicit. Lazy paths charge no extra pass.
        if (arm<=Exact && (ws.size()>2 || (ws.size()==2 && arm>=Id1)))
            s.build_entries+=r.volume;
        if (arm==Exact || limits[arm]) {
            for (std::size_t i=0;i<ws.size();++i) {
                U b=cells[r.at+i].added,n=index.posting(ws[i]).size()-1;
                const U count=std::min(b,n-b);
                if (arm==Exact || count<=limits[arm]) s.ids+=count;
            }
        }
    }
    void ready(Id v,unsigned cause) {
        Row& r=rows[v];
        const unsigned prior=r.ready;
        if (!prior) account_build(v,Stream4);
        if (cause!=Stream && !(prior&(Src|Right))) {
            account_build(v,Lazy0);
            account_build(v,Lazy4);
        }
        if (cause==Right && !(prior&Right)) account_build(v,Right4);
        r.ready|=cause;
    }
    void activate(Id v,Id canonical,bool made) {
        activated_raw=v;
        generated=made && v==canonical;
        if (active_id!=canonical) {
            for (const auto& col:columns) slot[col.w]=none;
            columns.clear();
            active_id=canonical;
        }
    }
    Column& column(Id w) {
        if (slot[w]==none) {
            slot[w]=Id(columns.size());
            columns.emplace_back(w);
        }
        return columns[slot[w]];
    }
    // Find the shortest sufficient prefix. A previously scanned longer prefix
    // remains reusable for this source. Each shadow has its own high-water mark.
    U scan(Id w,U limit,const std::vector<U>& active,U& misses) {
        Column& c=column(w);
        const auto& posting=index.posting(w);
        const U length=posting.size();
        auto& m=c.misses;
        while (U(m.size())*32<length && (m.empty() || m.back()<limit)) {
            const U start=U(m.size())*32, stop=std::min(start+32,length);
            Id count=m.empty()?0:m.back();
            for (U i=start;i<stop;++i) count+=!bit(active,posting[i]);
            replay_entries+=stop-start;
            m.push_back(count);
        }
        const auto it=std::lower_bound(m.begin(),m.end(),limit);
        if (it==m.end()) {misses=m.back();return length;}
        misses=*it;
        return std::min(length,U(it-m.begin()+1)*32);
    }
    U read(Id w,Path path,U offset) {
        auto& last=columns[slot[w]].cursor[path];
        const U delta=sub(offset,last);
        last=Id(std::max<U>(offset,last));
        return delta;
    }
    using Decisions=std::array<Verdict,Arms>;

    void reconstruct(Id v,const std::vector<U>& active) {
        // Only the unlimited control reconstructs long lists, one row at a time.
        ++unbounded_rebuilds;
        prioritize(v);
        new_epoch();
        const auto& ws=index.witnesses(v);
        exact_added.assign(ws.size(),0);
        for (Id i:order) {
            const auto& posting=index.posting(ws[i]);
            unbounded_reads+=posting.size();
            for (Id x:posting) if (x!=v && seen[x]!=stamp) {
                seen[x]=stamp;
                exact_added[i]+=bit(active,x);
            }
        }
    }

    void refine(Id v,const std::vector<U>& active,U t,U lower,U upper,Decisions& out) {
        const Row& r=rows[v];
        bool rebuilt=false;
        U probes=0;
        // Visit complete short lists first, in tiers. Longer caps thus extend
        // the preceding cap without changing the order of its checks.
        for (unsigned a=Id1;a<=Exact;++a) {
            for (const auto& p:pending) {
                const unsigned tier=p.len<=1 ? Id1 : p.len<=2 ? Id2 :
                                    p.len<=4 ? Id4 : p.len<=8 ? Id8 : Exact;
                if (tier!=a) continue;
                const auto& cell=cells[r.at+p.pos];
                U value=0;
                if (p.len<=8) {
                    for (U j=0;j<p.len;++j) value+=bit(active,ids[cell.start+j]);
                    if (cell.added>p.len) value=p.hits-value;
                } else {
                    if (!rebuilt) {reconstruct(v,active);rebuilt=true;}
                    value=exact_added[p.pos];
                }
                probes+=p.len;
                require(p.lo<=value && value<=p.hi,"invalid exception contribution");
                lower+=value-p.lo;
                upper-=p.hi-value;
                if (lower>=t || upper<t) {
                    for (unsigned k=a;k<=Exact;++k) {
                        out[k].probes=probes;
                        out[k].set(lower>=t);
                    }
                    return;
                }
            }
            out[a].probes=probes;
        }
        throw std::logic_error("unbounded list did not settle completed counts");
    }

    void decide(const QualificationEvidence& proof,Id v,U t,const std::vector<U>& active,
                bool prefix,Decisions& out,bool& initial) {
        const auto& ws=index.witnesses(v);
        const auto& row=rows[v];
        const U d=index.degree(v),allowed=d-t;
        U lo=1,hi=d;
        for (std::size_t i=0;i<ws.size();++i)
            if (proof.source_tags[ws[i]]==proof.source) lo+=cells[row.at+i].added;
        require(lo<=d && lo+proof.max_missing>=d,"invalid initial lower");
        initial=lo>=t;
        if (initial) {
            out[CountOnly].set(true);
            out[Zero].set(true);
        }
        U missing=0,remaining=proof.max_missing;
        pending.clear();
        if (prefix) for (std::size_t i=0;i<ws.size();++i) {
            if (out[Fixed].decided && out[CountOnly].decided && out[Zero].decided) break;
            const Id w=ws[i];
            if (proof.source_tags[w]==proof.source) continue;
            const U b=cells[row.at+i].added;
            const bool base_live=!out[Fixed].decided;
            const bool count_live=!out[CountOnly].decided;
            const bool zero_live=!out[Zero].decided && b>0;
            if (!b && !out[Zero].decided) ++skipped_zero;
            if (!base_live && !count_live && !zero_live) continue;
            U miss=0;
            const U need=scan(w,allowed+1,active,miss);
            if (base_live) {
                const auto delta=read(w,Base,need);
                shared_reuses+=!delta;
                out[Fixed].prefix+=delta;
            }
            if (count_live) out[CountOnly].prefix+=read(w,Counts,need);
            if (zero_live) out[Zero].prefix+=read(w,Skip,need);
            if ((row.ready&(Src|Right)) ? count_live : base_live)
                out[Lazy0].prefix+=read(w,Lazy,need);
            if ((row.ready&Right) ? count_live : base_live)
                out[Right4].prefix+=read(w,RightOnly,need);
            if (row.ready ? count_live : base_live)
                out[Stream4].prefix+=read(w,PlusStream,need);
            const U p=index.posting(w).size();
            if (miss>allowed || p-miss>=t) {
                const bool yes=miss<=allowed;
                if (base_live) out[Fixed].set(yes);
                if (count_live) out[CountOnly].set(yes);
                if (zero_live) out[Zero].set(yes);
                continue;
            }
            require(need==p && miss<p,"non-final private posting");
            const U hits=p-1-miss;
            if (base_live) {
                missing+=miss;
                require(hits<=remaining,"invalid A4-D budget");
                remaining-=hits;
                if (missing>allowed+proof.slack) out[Fixed].set(false);
                else if (remaining<=allowed) out[Fixed].set(true);
            }
            if (count_live || zero_live) {
                const U l=sub(b,miss),h=std::min(b,hits);
                lo+=l;
                hi-=b-h;
                require(lo<=hi,"invalid A9 interval");
                if (base_live) require(lo+remaining>=d && hi+missing<=d+proof.slack,
                                       "lost A4-D dominance");
                if (lo>=t || hi<t) {
                    if (count_live) out[CountOnly].set(lo>=t);
                    if (zero_live) out[Zero].set(lo>=t);
                } else if (l<h) {
                    pending.push_back({Id(i),l,h,hits,std::min(b,p-1-b)});
                }
            }
        }
        for (unsigned a=Id1;a<=Exact;++a) out[a]=out[CountOnly];
        if (prefix && !out[CountOnly].decided) refine(v,active,t,lo,hi,out);
        auto copy=[&](Arm dst,Arm src,U reads) {
            out[dst]=out[src];
            out[dst].prefix=reads;
        };
        const bool warm=row.ready&(Src|Right);
        copy(Lazy0,warm?CountOnly:Fixed,out[Lazy0].prefix);
        copy(Lazy4,warm?Id4:Fixed,out[Lazy0].prefix);
        copy(Right4,(row.ready&Right)?Id4:Fixed,out[Right4].prefix);
        copy(Stream4,row.ready?Id4:Fixed,out[Stream4].prefix);
    }

    void observe(const QualificationEvidence& proof,Id v,Id canonical,U t,bool yes,
                 const std::vector<U>& active,const ExactNeighborhoodCacheStats& before,
                 const ExactNeighborhoodCacheStats& after) {
        const Id u=proof.source;
        require(u==activated_raw && u!=v && bit(active,v) && proof.use_budget,"bad qualification input");
        if (generated) {
            ready(u,Src);
            generated=false;
        }
        Row& row=rows[v];
        const bool prefix=after.witness_bound_checks>before.witness_bound_checks;
        const bool stream=after.streaming_checks>before.streaming_checks;
        const bool fallback=stream || after.list_checks>before.list_checks ||
                            after.bitmap_checks>before.bitmap_checks;
        const U scanned=after.streaming_posting_entries-before.streaming_posting_entries;
        prefix_calls+=prefix;
        ++row.requests;
        row.fall+=fallback;
        if (stream) {
            if (row.streams++) {++stream_again;again_entries+=scanned;}
            else {
                ++stream_rows;
                require(scanned<=row.volume,"stream exceeded raw posting length");
                first_stream_tail+=row.volume-scanned;
                first_partial+=scanned<row.volume;
            }
            if (row.ready) {
                ++stream_hot;
                stream_hot_entries+=scanned;
            }
            row.stream_entries+=scanned;
            if (row.streams>1 && scanned<row.volume) {
                repeat_tail+=row.volume-scanned;
                ++repeat_partial;
            }
            if (scanned==row.volume) {
                require(distinct,"full stream did not see whole neighborhood");
                ++stream_complete;
            } else if (distinct) ++stream_distinct;
            else ++stream_partial;
        }
        if (row.ready&Src) ++source_opps;
        if (row.ready&Right) ++right_opps;
        if (row.ready&Stream) ++stream_opps;
        if (!row.ready) ++levels_cold;

        Decisions out{};
        bool initial=false;
        decide(proof,v,t,active,prefix,out,initial);
        require(out[Fixed].prefix==after.witness_entries_read-before.witness_entries_read,
                "prefix cursor replay mismatch");
        if (prefix) {
            require(out[Fixed].decided!=fallback,"A4-D fallback mismatch");
            require(out[Exact].decided,"missed exact decision");
        }
        const bool different=rows[u].owner!=row.owner;
        for (unsigned a=0;a<Arms;++a) {
            const auto& d=out[a];
            require(!d.decided || d.yes==yes,"counterfactual changed decision");
            const bool warm=a==Fixed ? false : a==Stream4 ? row.ready!=0 :
                a==Right4 ? (row.ready&Right)!=0 : a>=Lazy0 ? (row.ready&(Src|Right))!=0 : true;
            totals[a].charge(warm,warm&&initial,d,fallback,stream,scanned);
            if (different) cross[a].charge(warm,warm&&initial,d,fallback,stream,scanned);
            if (prefix && !d.decided && !fallback) {
                require(a==Zero,"nonzero strategy lost a baseline decision");
                ++totals[a].extra;
                if (different) ++cross[a].extra;
            }
        }
        // Never let the request which constructed a row consume that metadata.
        // Canonical siblings do not inherit its candidate-specific records.
        if (canonical==v) {
            if (stream && scanned==row.volume) ready(v,Stream);
            else if (!stream && after.misses>before.misses) ready(v,Right);
        }
    }
    void report(const std::filesystem::path& dir) {
        U singles=0, repeat_requests=0, repeated_rows=0;
        for (const auto& row:rows) {
            peak_targets=std::max(peak_targets,row.requests);
            auto& r=reuse[band(row.requests)];
            ++r.rows;
            r.requests+=row.requests;
            r.fall+=row.fall;
            r.streams+=row.streams;
            r.entries+=row.stream_entries;
            singles+=row.requests==1;
            repeated_rows+=row.requests>1;
            repeat_requests+=sub(row.requests,1);
        }
        require(totals[Fixed].stream==stream_complete+stream_distinct+stream_partial,
                "stream completion accounting mismatch");
        require(totals[Exact].ids==short_total && totals[Id8].ids==ids.size(),"ID accounting");
        for (unsigned l=0;l<4;++l) require(totals[Id1+l].ids==short_counts[l],"ID count mismatch");
        std::ofstream results(dir/"replay.tsv"),dist(dir/"distribution.tsv");
        results.exceptions(std::ios::failbit|std::ios::badbit);
        dist.exceptions(std::ios::failbit|std::ios::badbit);
        results<<"scope\tmode\trequests\teligible\tinitial\tprefix_reads\tfallback\tstreams"
               <<"\tstream_entries\tid_probes\tbuilt_rows\tfields\tids\textra_build_entries"
               <<"\tavoided_prefix\tavoided_fallback\tavoided_stream_entries\textra_fallback\n";
        for (unsigned s=0;s<2;++s) {
            const auto& data=s?cross:totals;
            const auto& b=data[Fixed];
            for (unsigned a=0;a<Arms;++a) {
                const auto& x=data[a];
                const auto& build=totals[a];
                require(x.requests==b.requests && x.full<=b.full && x.stream<=b.stream &&
                        x.entries<=b.entries,"bad fallback total");
                results<<(s?"cross":"all")<<'\t'<<names[a]<<'\t'<<x.requests<<'\t'<<x.eligible
                       <<'\t'<<x.initial<<'\t'<<x.prefix<<'\t'<<x.full<<'\t'<<x.stream<<'\t'<<x.entries
                       <<'\t'<<x.probes<<'\t'<<build.built<<'\t'<<build.fields<<'\t'<<build.ids
                       <<'\t'<<build.build_entries<<'\t'<<std::int64_t(b.prefix)-std::int64_t(x.prefix)
                       <<'\t'<<b.full-x.full<<'\t'<<b.entries-x.entries<<'\t'<<x.extra<<'\n';
            }
        }
        dist<<"band\tposting_length\tadded\tduplicate\tshort_side\tright_rows"
            <<"\tright_requests\tright_fallback\tright_streams\tright_stream_entries\n";
        const char* bins[]={"0","1","2","3-4","5-8","9-16","17-64","65+"};
        for (unsigned i=0;i<8;++i) {
            const auto& c=histogram[i];
            const auto& r=reuse[i];
            dist<<bins[i]<<'\t'<<c.entries<<'\t'<<c.added<<'\t'<<c.duplicate<<'\t'<<c.shorter
                <<'\t'<<r.rows<<'\t'<<r.requests<<'\t'<<r.fall<<'\t'<<r.streams<<'\t'<<r.entries<<'\n';
        }
        std::cout<<"a9_cells="<<all_cells<<"\na9_raw_work="<<raw_work
                 <<"\na9_max_right_requests="<<peak_targets
                 <<"\na9_first_partial="<<first_partial<<"\na9_first_tail="<<first_stream_tail
                 <<"\na9_repeat_partial="<<repeat_partial<<"\na9_repeat_tail="<<repeat_tail
                 <<"\na9_stream_hot="<<stream_hot<<"\na9_stream_hot_entries="<<stream_hot_entries
                 <<"\na9_requests="<<totals[Fixed].requests<<"\na9_prefix_calls="<<prefix_calls
                 <<"\na9_prefix="<<totals[Fixed].prefix<<"\na9_fallback="<<totals[Fixed].full
                 <<"\na9_streams="<<totals[Fixed].stream<<"\na9_stream_entries="<<totals[Fixed].entries
                 <<"\na9_stream_rows="<<stream_rows<<"\na9_stream_again="<<stream_again
                 <<"\na9_again_entries="<<again_entries<<"\na9_stream_complete="<<stream_complete
                 <<"\na9_stream_distinct_only="<<stream_distinct<<"\na9_stream_partial="<<stream_partial
                 <<"\na9_single_rows="<<singles<<"\na9_repeated_rows="<<repeated_rows
                 <<"\na9_repeat_requests="<<repeat_requests<<"\na9_cold_requests="<<levels_cold
                 <<"\na9_prior_source="<<source_opps<<"\na9_prior_right="<<right_opps
                 <<"\na9_prior_stream="<<stream_opps<<"\na9_shared_reuses="<<shared_reuses
                 <<"\na9_zero_skipped="<<skipped_zero<<"\na9_replay_entries="<<replay_entries
                 <<"\na9_unbounded_rebuilds="<<unbounded_rebuilds
                 <<"\na9_unbounded_reads="<<unbounded_reads<<'\n';
    }
};

OverlapAudit::OverlapAudit(const FactorIndex& index):state_(std::make_unique<Impl>(index)) {}
OverlapAudit& OverlapAudit::get(const FactorIndex& index) {
    static OverlapAudit audit(index);
    require(&audit.state_->index==&index,"one query per A9 diagnostic process");
    return audit;
}
void OverlapAudit::activated(Id v,Id canonical,bool generated) {state_->activate(v,canonical,generated);}
void OverlapAudit::streamed(bool all_distinct) {state_->distinct=all_distinct;}
void OverlapAudit::observe(const QualificationEvidence& evidence,Id right,Id canonical,U t,
                           bool answer,const std::vector<U>& active,
                           const ExactNeighborhoodCacheStats& before,
                           const ExactNeighborhoodCacheStats& after) {
    state_->observe(evidence,right,canonical,t,answer,active,before,after);
}
void OverlapAudit::report(const std::filesystem::path& directory) {state_->report(directory);}
} // namespace hinscan
