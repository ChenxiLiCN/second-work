// Read-only A7 opportunity replay. Drive the real A5 execution, retain only
// one source's decisions, and compare the candidate stream after virtual skips.
#include "hin/HinGraph.h"
#include "scan/OrderedScan.h"
#include "scan/ScanCommon.h"
#include <array>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <tuple>

namespace {
using namespace hinscan;
using Id = VertexId;
using U = std::uint64_t;
using Signed = std::int64_t;
constexpr unsigned mu=5;
constexpr unsigned counts[] = {4,8,16};
constexpr const char* rules[] = {"ideal","safe","or","lane","cut"};
constexpr unsigned per_size=5;
constexpr unsigned cases=3*per_size;
constexpr unsigned all=(1U<<cases)-1;

void require(bool valid,const char* reason) {
    if (!valid) throw std::logic_error(reason);
}
unsigned bits(U x) {
    x -= (x>>1)&0x5555555555555555ULL;
    x = (x & 0x3333333333333333ULL)+((x>>2)&0x3333333333333333ULL);
    return unsigned(((((x+(x>>4))&0x0f0f0f0f0f0f0f0fULL)*0x0101010101010101ULL)>>56));
}

struct Stats {
    U blocks=0, eligible=0, tested=0, jumped=0, skipped=0, unused=0, partial=0;
    U incoming=0, owned=0, saved=0, extra=0, rechecked=0, read=0;
    U build=0, directory=0, gate=0, retained_cache=0;
};
struct Event {
    bool called=false, positive=false, tested=false, cache=false, seen=false, negative=false;
    unsigned gone=all, any=0;
    std::array<Id,cases> reach{};
};
struct State {
    U lower=1, upper=0, raw=0;
    bool seed=false, safe=false, finished=false;
    Id cut=0;
    bool pending() const { return !seed && !finished && lower<mu && upper>=mu; }
    void update(bool yes) {
        if (!pending()) return;
        if (yes) ++lower;
        else --upper;
    }
};
struct Range { std::size_t lo,hi; };
struct Stratum { U blocks=0, ideal=0, safe=0, tested=0, simple=0, lane=0, cut=0, unused=0; };

class Replay {
    const FactorIndex& index;
    SimilarityThreshold eps;
    const OrderedStats& base;
    NeighborhoodMask masks;
    std::vector<Id> order,rank,active;
    std::vector<State> states;
    std::vector<Event> events;
    std::vector<U> degrees;
    std::vector<unsigned> occupied,posting_bits;
    std::array<Stats,cases> work{};
    std::map<std::tuple<unsigned,unsigned,unsigned,bool>,Stratum> strata;
    std::size_t cursor=0;
    U calls=0, seen_tests=0, cache_calls=0, candidates=0, incoming=0;
    U earlier_copies=0, incoming_copies=0, live_copies=0;
    Id last=0;
    bool started=false;

    U threshold(Id u,Id v) const {
        const U a=degrees[u],b=degrees[v];
        U t=eps.required_common_neighbors(a,b);
        while (!eps.certifies_common(t,a,b)) ++t;
        while (t && eps.certifies_common(t-1,a,b)) --t;
        return t;
    }
    const U* mask(Id u) const { return masks.fixed1024_words(u); }
    bool negative(Id u,Id v) const {
        const U* a=mask(u);
        const U* b=mask(v);
        U common=0;
        for (unsigned j=0;j<16;++j) common+=bits(a[j]&b[j]);
        return common+std::min(degrees[u]-occupied[u],degrees[v]-occupied[v]) < threshold(u,v);
    }
    Range window(Id u,const std::vector<Id>& row) const {
        const auto mid=std::lower_bound(row.begin(),row.end(),rank[u],
            [&](Id x,Id key){return rank[x]<key;});
        require(mid!=row.end() && *mid==u,"missing source in posting");
        const auto lo=std::partition_point(row.begin(),mid,[&](Id v){
            return !eps.certifies_common(degrees[v],degrees[v],degrees[u]);});
        const auto hi=std::partition_point(mid,row.end(),[&](Id v){
            return eps.certifies_common(degrees[u],degrees[u],degrees[v]);});
        return {std::size_t(lo-row.begin()),std::size_t(hi-row.begin())};
    }
    void prepare() {
        std::iota(order.begin(),order.end(),Id{0});
        for (Id u : order) states[u].upper=degrees[u]=index.degree(u);
        std::sort(order.begin(),order.end(),[&](Id u,Id v){
            return degrees[u]==degrees[v] ? u<v : degrees[u]<degrees[v];});
        MaskStats temp;
        masks.build(index,eps,order,MaskMode::Fixed1024,temp);
        for (std::size_t i=0;i<order.size();++i) {
            const auto u=order[i];
            rank[u]=Id(i);
            for (unsigned j=0;j<16;++j) occupied[u]+=bits(mask(u)[j]);
        }
        for (Id w=0;w<index.center_count();++w) {
            const auto& row=index.degree_ordered_posting(w);
            const auto end=detail::connected_prefix_end(index,eps,row,mu-1);
            for (auto it=row.begin();it!=end;++it) states[*it].seed=true;
            for (unsigned a=0;a<3;++a) {
                const unsigned k=counts[a];
                for (unsigned r=2;r<=4;++r) {
                    auto& s=work[per_size*a+r];
                    s.directory+=row.size()/k;
                    // Model one eager read of each member's 16 words.
                    if (r!=4) s.build+=row.size()/k*k*16;
                }
            }
            // The posting itself supplies a mandatory common-bit floor.
            // Recompute it in the diagnostic using the production ID mapping.
            posting_bits[w]=masks.posting_occupancy(row);
        }
        for (Id u : order) {
            auto& x=states[u];
            x.safe=!x.pending();
            if (x.safe) continue;
            for (auto w : index.witnesses(u)) {
                const auto& row=index.degree_ordered_posting(w);
                const auto span=window(u,row);
                x.raw+=span.hi-span.lo-1;
                x.safe |= row.size()-(span.hi-span.lo)>=mu-1;
            }
            x.safe |= degrees[u]>=x.raw+mu;
        }
    }

    // A block is inspected only at its first live rank. A suffix past the
    // actual early stop contributes to the summary, but earns no savings.
    void inspect(Id u,Id w,const std::vector<Id>& row,Range span,std::size_t stop,
                 unsigned a,bool immune,bool early) {
        const unsigned k=counts[a], offset=per_size*a;
        const unsigned flags=((1U<<per_size)-1)<<offset;
        const auto degree_band=degrees[u]<64 ? 0U : degrees[u]<256 ? 1U : 2U;
        const auto length_band=row.size()<16 ? 0U : row.size()<64 ? 1U : 2U;
        for (auto pos=span.lo;pos<stop;) {
            const std::size_t next=pos+k;
            if (pos%k || next>span.hi ||
                (rank[row[pos]]<=rank[u] && rank[u]<=rank[row[next-1]])) {
                if (row[pos]!=u) events[row[pos]].gone &= ~flags;
                ++pos;
                continue;
            }
            const auto first=row[pos], tail=row[next-1];
            const auto live=std::min(stop,next)-pos;
            auto& str=strata[{k,length_band,degree_band,early}];
            ++str.blocks;
            bool ideal=true, safe=immune;
            // Independent control: an earlier owner's cut is final. Every
            // item was handled already, even if its decision was positive.
            const bool earlier=rank[tail]<rank[u];
            bool covered=earlier;
            U largest_loss=0, least_occupied=1024;
            for (auto p=pos;p<next;++p) {
                const auto v=row[p];
                ideal &= p<stop ? events[v].negative : negative(u,v);
                safe &= states[v].safe || rank[v]<rank[u];
                covered &= states[v].cut>rank[u];
                largest_loss=std::max(largest_loss,degrees[v]-occupied[v]);
                least_occupied=std::min<U>(least_occupied,occupied[v]);
            }
            str.ideal+=ideal;
            str.safe+=safe && ideal;
            const U lo=threshold(u,first), hi=threshold(u,tail);
            const auto sub=[](U x,U y) {return x>y ? x-y : U{0};};
            const U demand=std::max(sub(lo,std::min(degrees[u]-occupied[u],largest_loss)),
                                    sub(least_occupied,degrees[tail]-hi));
            const bool test=safe && demand>posting_bits[w];
            bool plain=false,lane=false;
            if (test) {
                ++str.tested;
                U sum=0,limited=0;
                for (unsigned j=0;j<16;++j) {
                    U combined=0;
                    unsigned cap=0;
                    for (auto p=pos;p<next;++p) {
                        const U z=mask(row[p])[j];
                        combined|=z;
                        cap=std::max(cap,bits(z));
                    }
                    const auto hits=bits(mask(u)[j]&combined);
                    if (sum<demand) work[offset+2].read+=2;
                    work[offset+3].read+=2;
                    sum+=hits;
                    limited+=std::min(hits,cap);
                    if (limited>=demand) break;
                }
                plain=sum<demand;
                lane=limited<demand;
                require(!plain || lane,"word cap weakened OR");
                require(!lane || ideal,"block accepted a possible neighbor");
            }
            str.simple+=plain;
            str.lane+=lane;
            str.cut+=covered;
            str.unused+=next-std::min(stop,next);
            const bool jump[]={ideal,ideal && safe,plain,lane,covered};
            unsigned omitted=0;
            for (unsigned r=0;r<per_size;++r) {
                const unsigned slot=offset+r;
                auto& s=work[slot];
                ++s.blocks;
                s.eligible+=r==4 ? earlier : safe;
                if (r==4) s.tested+=earlier;
                else if (r>=2) {
                    s.tested+=test;
                    s.gate+=safe && !test;
                }
                if (!jump[r]) continue;
                ++s.jumped;
                s.skipped+=live;
                s.unused+=k-live;
                // Several postings can open a block at the same candidate.
                auto& reach=events[first].reach[slot];
                reach=std::max(reach,Id(rank[tail]+1));
                omitted|=1U<<slot;
            }
            for (auto p=pos;p<pos+live;++p) {
                auto& ev=events[row[p]];
                ev.any|=omitted;
                ev.gone&=~flags|omitted;
            }
            pos=next;
        }
    }

    bool immune_at_start=false;
    void finish_row() {
        const Id u=order[cursor];
        auto& state=states[u];
        if (!started && !state.pending()) {++cursor; return;}
        if (!started) immune_at_start=state.safe || degrees[u]+state.lower-1>=state.raw+mu;
        const bool early=!state.pending();
        const Id end=early ? last+1 : Id(order.size());
        Id expected_cut=0;
        for (auto w : index.witnesses(u)) {
            const auto& row=index.degree_ordered_posting(w);
            const auto span=window(u,row);
            const auto stop=std::size_t(std::lower_bound(row.begin()+span.lo,row.begin()+span.hi,
                            end,[&](Id v,Id r){return rank[v]<r;})-row.begin());
            for (auto p=span.lo;p<stop;++p) {
                const Id v=row[p];
                if (v==u) continue;
                ++live_copies;
                if (rank[v]<rank[u]) {
                    ++earlier_copies;
                    incoming_copies += rank[u]<states[v].cut;
                }
                auto& ev=events[v];
                if (!ev.seen) {
                    ev.seen=true;
                    ev.negative=negative(u,v);
                    require(!ev.positive || !ev.negative,"positive failed A5");
                    require(!ev.cache || !ev.negative,"cache request failed A5");
                    active.push_back(v);
                }
            }
            for (unsigned a=0;a<3;++a) inspect(u,w,row,span,stop,a,immune_at_start,early);
        }
        std::sort(active.begin(),active.end(),[&](Id i,Id j){return rank[i]<rank[j];});
        std::array<Id,cases> hull_end{};
        for (const auto v : active) {
            auto& ev=events[v];
            ++candidates;
            expected_cut=rank[v]+1;
            const bool is_incoming=rank[v]<rank[u] && rank[u]<states[v].cut;
            require(ev.called!=is_incoming,"reconstructed ownership mismatch");
            incoming+=is_incoming;
            for (unsigned j=0;j<cases;++j) {
                auto& s=work[j];
                const unsigned bit=1U<<j;
                hull_end[j]=std::max(hull_end[j],ev.reach[j]);
                const unsigned rule=j%per_size;
                if (ev.gone&bit) {
                    if (rule==4) require(is_incoming,"cut lost an owned pair");
                    else require(ev.negative && !ev.cache && !ev.positive,"lost a required pair");
                    if (is_incoming) ++s.incoming;
                    else ++s.owned;
                    s.saved+=ev.tested;
                    continue;
                }
                if (ev.any&bit) {
                    ++s.partial;
                    require(rank[v]<hull_end[j] && (rule==4 ? is_incoming : ev.negative),
                            "partial copy missed by guard");
                }
                if (is_incoming) continue;
                s.retained_cache+=ev.cache;
                if ((rule==2 || rule==3) && rank[v]<hull_end[j]) {
                    ++s.rechecked;
                    s.extra+=!ev.tested;
                }
            }
            ev=Event{};
        }
        state.cut=expected_cut;
        state.finished=true;
        active.clear();
        started=false;
        ++cursor;
    }

public:
    Replay(const FactorIndex& factor,SimilarityThreshold threshold,const OrderedStats& stats)
        : index(factor),eps(threshold),base(stats),order(index.vertex_count()),rank(order.size()),
          states(order.size()),events(order.size()),degrees(order.size()),occupied(order.size()),
          posting_bits(index.center_count()) {prepare();}

    void decide(Id u,Id v,OrderedPhase phase,bool positive) {
        if (phase!=OrderedPhase::Qualification) return;
        while (cursor<rank[u]) finish_row();
        require(cursor==rank[u] && states[u].pending(),"unexpected source");
        if (!started) immune_at_start=states[u].safe ||
            degrees[u]+states[u].lower-1>=states[u].raw+mu;
        require(!started || last<rank[v],"out-of-order candidate");
        started=true;
        last=rank[v];
        auto& ev=events[v];
        require(!ev.called,"duplicate decision");
        ev.called=true;
        ev.positive=positive;
        ev.tested=base.mask.tests>seen_tests;
        ev.cache=base.qualify_predicates>cache_calls;
        seen_tests=base.mask.tests;
        cache_calls=base.qualify_predicates;
        ++calls;
        states[u].update(positive);
        states[v].update(positive);
    }

    void finish(const std::filesystem::path& dir) {
        while (cursor<order.size()) finish_row();
        require(candidates==base.qualify_candidates && incoming==base.incoming &&
                calls==base.qualify_checks && cache_calls==base.qualify_predicates &&
                candidates==calls+incoming,"qualification replay mismatch");
        require(seen_tests==cache_calls+base.mask.qualify_rejects,"mask accounting");
        require(incoming<=incoming_copies && incoming_copies<=earlier_copies &&
                earlier_copies<=live_copies,"invalid early duplicate counts");
        std::ofstream report(dir/"a7.tsv"), detail(dir/"strata.tsv");
        report.exceptions(std::ios::badbit|std::ios::failbit);
        detail.exceptions(std::ios::badbit|std::ios::failbit);
        report<<"k\trule\tblocks\teligible\tfloor_skips\ttested\tskipped_blocks\tskipped_copies"
              <<"\tunused_tail\tgone_incoming\tgone_owned\tpartial_candidates\tbase_tests"
              <<"\tsaved_tests\tguard_tests\textra_tests\tremaining_tests\tretained_cache"
              <<"\tblock_words\tbuild_words\tdirectory_blocks\tpayload_bytes\tnet_words"
              <<"\tlive_copies\tearlier_copies\tincoming_copies\n";
        for (unsigned j=0;j<cases;++j) {
            const auto& s=work[j];
            const auto k=counts[j/per_size],rule=j%per_size;
            require(s.owned<=calls && s.incoming<=incoming && s.saved<=base.mask.qualify_rejects &&
                    s.retained_cache==cache_calls && s.saved<=s.owned &&
                    s.skipped+s.unused==s.jumped*k,"lost decision or invalid skipped volume");
            const Signed net=(Signed(s.saved)-Signed(s.extra))*32-Signed(s.read)-Signed(s.build);
            const U bytes=s.directory*(rule==4 ? sizeof(Id) : 128+16*(rule==3));
            report<<k<<'\t'<<rules[rule]<<'\t'<<s.blocks<<'\t'<<s.eligible<<'\t'<<s.gate
                  <<'\t'<<s.tested<<'\t'<<s.jumped<<'\t'<<s.skipped<<'\t'<<s.unused
                  <<'\t'<<s.incoming<<'\t'<<s.owned<<'\t'<<s.partial<<'\t'<<seen_tests
                  <<'\t'<<s.saved<<'\t'<<s.rechecked<<'\t'<<s.extra<<'\t'<<seen_tests-s.saved+s.extra
                  <<'\t'<<s.retained_cache<<'\t'<<s.read<<'\t'<<s.build<<'\t'<<s.directory
                  <<'\t'<<bytes<<'\t'<<net<<'\t'<<live_copies<<'\t'<<earlier_copies
                  <<'\t'<<incoming_copies<<'\n';
        }
        detail<<"k\tlength_band\tdegree_band\tearly_stop\tblocks\tideal\tsafe\ttested\tor\tlane\tcut\tunused_tail\n";
        for (const auto& entry : strata) {
            const auto [k,l,d,early]=entry.first;
            const auto& s=entry.second;
            detail<<k<<'\t'<<l<<'\t'<<d<<'\t'<<early<<'\t'<<s.blocks<<'\t'<<s.ideal
                  <<'\t'<<s.safe<<'\t'<<s.tested<<'\t'<<s.simple<<'\t'<<s.lane<<'\t'<<s.cut<<'\t'<<s.unused<<'\n';
        }
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        using namespace hinscan;
        if (argc!=6 || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a7 base.bri path epsilon 5 output");
        const auto graph=HinGraph::load_binary(argv[1]);
        const auto path=parse_meta_path(graph,argv[2]);
        if (path.size()<3 || path.size()%2==0 || !std::equal(path.begin(),path.end(),path.rbegin()))
            throw std::invalid_argument("symmetric path required");
        for (std::size_t p=1;p<path.size();++p)
            if (path[p]==path[p-1]) throw std::invalid_argument("inverse cross-type relations required");
        const auto factor=FactorIndex::build(graph,path);
        if (factor.vertex_count()<mu) throw std::invalid_argument("probe requires at least five targets");
        const auto eps=SimilarityThreshold::parse(argv[3]);
        if (!eps.numerator || eps.numerator>eps.denominator)
            throw std::invalid_argument("expected epsilon in (0,1]");
        OrderedStats stats;
        Replay replay(factor,eps,stats);
        auto observer=[&](VertexId u,VertexId v,OrderedPhase p,bool yes){replay.decide(u,v,p,yes);};
        const auto result=run_ordered_scan(factor,eps,mu,32ULL<<20,stats,observer,
                                           OrderedBounds::Duplicate,MaskMode::Fixed1024);
        write_pscan_on_fli_results(argv[5],argv[3],mu,result);
        replay.finish(argv[5]);
        const auto& c=result.stats.adaptive_cache;
        std::cout<<"algorithm=a7_opportunity\nqualify_candidates="<<stats.qualify_candidates
                 <<"\nincoming_decisions="<<stats.incoming<<"\nqualify_checks="<<stats.qualify_checks
                 <<"\nqualify_predicates="<<stats.qualify_predicates
                 <<"\nmask_qualify_rejects="<<stats.mask.qualify_rejects
                 <<"\nmask_tests="<<stats.mask.tests
                 <<"\nwitness_entries_read="<<c.witness_entries_read
                 <<"\nadaptive_full_checks="<<c.streaming_checks+c.list_checks+c.bitmap_checks
                 <<"\nall_passed=1\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"diagnose_v3a7: "<<e.what()<<'\n';
        return 1;
    }
}
