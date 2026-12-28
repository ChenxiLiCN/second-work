// Instrumentation only. Probe A8 opportunities on an unmodified no_endpoint trace.
#include "hin/HinGraph.h"
#include "scan/OrderedScan.h"
#include "scan/ScanCommon.h"
#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <limits>
#include <map>
#include <stdexcept>
#include <tuple>
#include <vector>

#ifndef HINSCAN_A8_AUDIT
#error Build the isolated diagnose_v3a8 target
#endif

namespace {
using namespace hinscan;
using Id=VertexId;
using U=std::uint64_t;
using I=std::int64_t;
constexpr Id none=std::numeric_limits<Id>::max();
constexpr U mu=5;

void check(bool ok,const char* message) {
    if (!ok) throw std::logic_error(message);
}

unsigned pop(U x) {
    x -= (x>>1)&0x5555555555555555ULL;
    x=(x&0x3333333333333333ULL)+((x>>2)&0x3333333333333333ULL);
    return unsigned((((x+(x>>4))&0x0f0f0f0f0f0f0f0fULL)*0x0101010101010101ULL)>>56);
}

unsigned offset(U bit) {
    return pop(bit-1);
}

struct Work {
    U pairs=0,positive=0,mask=0,cache=0,prefix=0,stream=0,full=0,units=0;
    U beyond=0, beyond_prefix=0, beyond_stream=0;
    void add(const Work& x) {
        pairs+=x.pairs; positive+=x.positive; mask+=x.mask; cache+=x.cache;
        prefix+=x.prefix; stream+=x.stream; full+=x.full; units+=x.units;
        beyond+=x.beyond; beyond_prefix+=x.beyond_prefix; beyond_stream+=x.beyond_stream;
    }
};

struct Source {
    Id anchor=none;
    bool seed=false;
    Work inside, outside;
};

struct Group {
    U g=0,pending=0,sources=0,common=0,external=0,packed=0,support=0;
    U dense=0,exceptions=0,classes=0,base=0,positive=0,adjust=0;
    U cheap_core=0,cheap_noncore=0;
    U union_read=0,universe=0,unique_columns=0,one_core=0,one_noncore=0,isolated=0;
    Work inside, outside, early_outside, isolated_in, one_out;
    U covered=0,mask_limit=0,minority=0,singletons=0;
};

// All cells are additive. One group can occur in several independent
// scenarios, but fits exactly one stratum.
using Totals=std::map<std::string,U>;
void add_work(Totals& t,const std::string& label,const Work& x) {
    t[label+"_pairs"]+=x.pairs;
    t[label+"_positive"]+=x.positive;
    t[label+"_mask"]+=x.mask;
    t[label+"_cache"]+=x.cache;
    t[label+"_prefix"]+=x.prefix;
    t[label+"_stream"]+=x.stream;
    t[label+"_full"]+=x.full;
    t[label+"_units"]+=x.units;
    t[label+"_beyond"]+=x.beyond;
    t[label+"_beyond_prefix"]+=x.beyond_prefix;
    t[label+"_beyond_stream"]+=x.beyond_stream;
}

void collect(Totals& t,const Group& x) {
    ++t["groups"];
    t["vertices"]+=x.g;
    t["pending"]+=x.pending;
    t["active_sources"]+=x.sources;
    t["common_read"]+=x.common;
    t["common_size"]+=x.covered;
    t["external_read"]+=x.external;
    t["packed_read"]+=x.packed;
    t["support"]+=x.support;
    t["dense_columns"]+=x.dense;
    t["minority_ids"]+=x.minority;
    t["singletons"]+=x.singletons;
    t["exception_pairs"]+=x.exceptions;
    t["class_square"]+=x.classes*x.classes;
    t["pre_mask_limit"]+=x.mask_limit;
    t["adjustments"]+=x.adjust;
    t["common_core"]+=x.positive;
    t["cheap_core"]+=x.cheap_core;
    t["cheap_noncore"]+=x.cheap_noncore;
    t["union_read"]+=x.union_read;
    t["universe"]+=x.universe;
    t["unique_columns"]+=x.unique_columns;
    t["one_core"]+=x.one_core;
    t["one_noncore"]+=x.one_noncore;
    t["isolated"]+=x.isolated;
    add_work(t,"in",x.inside);
    add_work(t,"out",x.outside);
    add_work(t,"seed_out",x.early_outside);
    add_work(t,"isolated_in",x.isolated_in);
    add_work(t,"one_out",x.one_out);
}

struct Audit {
    const FactorIndex& index;
    SimilarityThreshold eps;
    const OrderedStats& stats;
    std::vector<Source> sources;
    std::vector<U> degree;
    std::vector<Id> size;
    std::vector<Id> order;
    Work previous, qualification, all_inside, all_cross, floor, local;
    std::map<std::string,Totals> totals;
    std::map<std::tuple<unsigned,unsigned,unsigned>,Totals> bands;
    // Scratch shared by all groups. Clear only touched entries.
    std::vector<Id> freq, occupancy, sole;
    std::vector<U> present,word;
    std::vector<unsigned char> in_common;
    U budget;

    Audit(const FactorIndex& ix,const SimilarityThreshold& threshold,const OrderedStats& s)
        :index(ix),eps(threshold),stats(s),sources(ix.vertex_count()),degree(sources.size()),
         size(sources.size()),order(sources.size()),freq(ix.center_count()),occupancy(sources.size()),
         sole(sources.size()),
         present(ix.center_count()),word(sources.size()),in_common(sources.size()),
         budget(4*ix.stats().half_path_incidences) {
        detail::DisjointSet sets(sources.size());
        std::iota(order.begin(),order.end(),Id{0});
        for (Id i:order) degree[i]=index.degree(i);
        for (Id w=0;w<index.center_count();++w) {
            const auto& row=index.degree_ordered_posting(w);
            const auto end=detail::connected_prefix_end(index,eps,row,mu-1);
            for (auto it=row.begin();it!=end;++it) sources[*it].seed=true;
            for (auto v:row) {
                if (v!=row.front()) sets.unite(row.front(),v);
                auto& a=sources[v].anchor;
                // Ties keep the lowest witness ID.
                if (a==none || index.posting(a).size()<row.size()) a=w;
            }
        }
        std::vector<Id> sizes(sources.size());
        for (Id v:order) ++sizes[sets.find(v)];
        for (Id v:order) size[v]=sizes[sets.find(v)];
        std::sort(order.begin(),order.end(),[&](Id x,Id y) {
            return degree[x]!=degree[y] ? degree[x]<degree[y] : x<y;
        });
    }
    void observe(Id i,Id j,OrderedPhase phase,bool yes) {
        if (phase!=OrderedPhase::Qualification) return;
        const Work current{previous.pairs+1,previous.positive+yes,stats.observed_mask,
            stats.observed_cache,stats.observed_prefix,stats.observed_stream,
            stats.observed_full,stats.observed_units};
        Work d{1,U(yes),current.mask-previous.mask,current.cache-previous.cache,
            current.prefix-previous.prefix,current.stream-previous.stream,
            current.full-previous.full,current.units-previous.units};
        check(d.cache<=d.mask && d.mask<=1 && d.full<=d.cache,"invalid decision snapshot");
        // Also report opportunities after subtracting all original requests
        // that the cheaper component-size lower bound can already resolve.
        if (degree[i]+degree[j]<size[i]+stats.observed_required) {
            d.beyond=d.cache;
            d.beyond_prefix=d.prefix;
            d.beyond_stream=d.stream;
        }
        previous=current;
        qualification.add(d);
        auto& s=sources[i];
        check(s.anchor!=none && sources[j].anchor!=none,"isolated candidate");
        if (s.anchor==sources[j].anchor) {
            s.inside.add(d);
            all_inside.add(d);
        } else {
            s.outside.add(d);
            all_cross.add(d);
        }
        // A lower bound only avoids downstream work on requests that would
        // have reached the cache. It must never flag a true negative.
        if (degree[i]+degree[j]>=size[i]+stats.observed_required) {
            check(yes,"component lower bound is not positive");
            if (d.cache) local.add(d);
            if (d.cache && degree[i]+degree[j]>=sources.size()+stats.observed_required)
                floor.add(d);
        }
    }
    U required(Id i,Id j) const {
        auto t=eps.required_common_neighbors(degree[i],degree[j]);
        while (!eps.certifies_common(t,degree[i],degree[j])) ++t;
        while (t && eps.certifies_common(t-1,degree[i],degree[j])) --t;
        return t;
    }

    // Upper bound on pairs that could reach the mask. A pending source
    // only sees compatible partners above the known common posting proof.
    U opportunities(const std::vector<Id>& row,U mass) const {
        U total=0,twice=0;
        std::vector<U> pending(1,0);
        for (auto x:row) pending.push_back(pending.back()+(!sources[x].seed && degree[x]>=mu));
        for (std::size_t a=0;a<row.size();++a) {
            if (pending[a]==pending[a+1]) continue;
            auto u=row[a];
            const auto mid=row.begin()+a;
            auto lo=std::partition_point(row.begin(),mid,[&](Id v){
                return !eps.certifies_common(degree[v],degree[u],degree[v]);});
            const auto hi=std::partition_point(mid,row.end(),[&](Id v){
                return eps.certifies_common(degree[u],degree[u],degree[v]);});
            lo=std::partition_point(lo,hi,[&](Id v){
                return eps.certifies_common(mass,degree[u],degree[v]);});
            const U self=lo<=mid && mid<hi;
            total+=U(hi-lo)-self;
            twice+=pending[hi-row.begin()]-pending[lo-row.begin()]-self;
        }
        check(twice%2==0,"unbalanced opportunity interval");
        return total-twice/2;
    }

    // Block streaming: one 64-bit word per touched external vertex, never
    // a g-by-n table. Broadcast a posting to all local members in its word.
    template<class Visit>
    void sweep(const std::vector<Id>& row,Visit visit) {
        std::vector<Id> used,columns;
        for (std::size_t start=0;start<row.size();start+=64) {
            const auto len=std::min<std::size_t>(64,row.size()-start);
            for (unsigned b=0;b<len;++b) {
                for (auto w:index.witnesses(row[start+b])) {
                    if (freq[w]==row.size()) continue;
                    if (!present[w]) used.push_back(w);
                    present[w]|=U{1}<<b;
                }
            }
            for (Id w:used) {
                for (Id x:index.posting(w)) {
                    if (in_common[x]) continue;
                    if (!word[x]) columns.push_back(x);
                    word[x]|=present[w];
                }
                present[w]=0;
            }
            visit(start,len,columns,used);
            for (auto x:columns) word[x]=0;
            columns.clear();
            used.clear();
        }
    }

    // Add val to set lanes. When dense, increment a shared constant and
    // correct only its holes. The low-bit expression never shifts by 64.
    static U adjust(U bits,U len,I val,std::array<I,64>& delta,I& common) {
        if (2*pop(bits)>len) {
            common+=val;
            val=-val;
            bits^=len==64 ? ~U{0} : (U{1}<<len)-1;
        }
        U visits=0;
        while (bits) {
            const auto low=bits & (U{0}-bits);
            delta[offset(low)]+=val;
            bits-=low;
            ++visits;
        }
        return visits;
    }

    Group analyze(const std::vector<Id>& row,const PscanOnFliResult& result) {
        Group x;
        x.g=row.size();
        std::vector<Id> tables,covered,external;
        for (Id i:row) {
            const auto& src=sources[i];
            x.sources+=bool(src.inside.pairs+src.outside.pairs);
            x.pending+=!src.seed && degree[i]>=mu;
            x.inside.add(src.inside);
            x.outside.add(src.outside);
            for (auto w:index.witnesses(i)) if (freq[w]++==0) tables.push_back(w);
        }
        x.mask_limit=opportunities(row,index.posting(sources[row.front()].anchor).size());
        check(x.inside.mask<=x.mask_limit,"mask opportunity underestimated");
        for (Id w:tables) {
            const auto& posting=index.posting(w);
            if (freq[w]!=x.g) {
                x.external+=U(freq[w])*posting.size();
                x.union_read+=posting.size();
                continue;
            }
            x.common+=posting.size();
            for (Id i:posting) if (!in_common[i]) {
                in_common[i]=1;
                covered.push_back(i);
            }
        }
        x.covered=covered.size();
        check(x.covered>=x.g,"common set excludes group members");
        std::vector<Id> private_count(x.g);

        // First pass: exact column lengths and an independent per-row
        // digest of the reconstructed closed degrees.
        sweep(row,[&](auto start,U len,const auto& columns,const auto& used){
            for (auto w:used) x.packed+=index.posting(w).size();
            I constant=0;
            std::array<I,64> local_hits{};
            for (Id y:columns) {
                if (!occupancy[y]) external.push_back(y);
                const auto s=pop(word[y]);
                if (s==1 && !occupancy[y]) sole[y]=Id(start+offset(word[y]));
                x.support+=s;
                occupancy[y]+=s;
                adjust(word[y],len,1,local_hits,constant);
            }
            for (unsigned b=0;b<len;++b)
                check(I(degree[row[start+b]])==I(x.covered)+constant+local_hits[b],
                      "A8 factored degree mismatch");
        });
        check(x.packed<=x.external && x.support<=x.external,"inconsistent packed cost");
        U dense_multi=0;
        x.universe=x.covered+external.size();
        for (Id y:external) {
            const U s=occupancy[y],e=std::min(s,x.g-s);
            check(s<=x.g,"invalid support");
            if (s==1) {
                ++private_count[sole[y]];
                ++x.unique_columns;
            }
            x.dense+=2*s>x.g;
            dense_multi+=2*s>x.g && e>=2;
            x.minority+=e;
            x.singletons+=e==1;
            if (e>=2) {
                const U add=e*(e-1)/2;
                check(x.exceptions<=(std::numeric_limits<U>::max()/4)-add,"exception count overflow");
                x.exceptions+=add;
            }
        }
        x.base=x.covered+x.dense;
        std::vector<I> loss(x.g),extra(x.g);
        // Second pass: loss and number of non-singleton exception lists per
        // endpoint, from the same words, without listing any induced pairs.
        sweep(row,[&](auto start,U len,const auto& columns,const auto&){
            std::array<I,64> miss{},exceptions{};
            I loss0=x.dense,exc0=dense_multi;
            for (Id y:columns) {
                const U s=occupancy[y];
                const bool dense=2*s>x.g;
                if (dense) x.adjust+=adjust(word[y],len,-1,miss,loss0);
                if (std::min(s,x.g-s)>=2)
                    x.adjust+=adjust(word[y],len,dense ? -1 : 1,exceptions,exc0);
            }
            for (unsigned b=0;b<len;++b) {
                loss[start+b]=miss[b]+loss0;
                extra[start+b]=exceptions[b]+exc0;
                check(loss[start+b]>=0 && loss[start+b]<=I(x.dense) && extra[start+b]>=0,
                      "negative or excessive residual count");
            }
        });
        for (Id y:external) occupancy[y]=0;
        for (Id y:covered) in_common[y]=0;
        for (auto w:tables) freq[w]=0;

        // The first five by each key suffice for the two *sufficient* tests.
        using Key=std::pair<I,std::size_t>;
        std::vector<Key> upper,lower;
        std::vector<I> sorted_loss=loss;
        std::sort(sorted_loss.begin(),sorted_loss.end());
        x.classes=std::unique(sorted_loss.begin(),sorted_loss.end())-sorted_loss.begin();
        for (std::size_t i=0;i<row.size();++i) {
            const auto v=row[i];
            const auto p=eps.numerator,q=eps.denominator;
            // Downward rounding required. Huge decimals take a weaker safe
            // bound rather than risking overflow in this optional diagnostic.
            const U gamma=q<=10000 ? (2*p*p*degree[v])/(p*p+q*q) : 0;
            lower.emplace_back(2*loss[i]+I(required(v,v)),i);
            upper.emplace_back(2*loss[i]-extra[i]+I(gamma),i);
        }
        const auto k=std::min<std::size_t>(mu,row.size());
        for (auto* keys : {&lower,&upper})
            std::partial_sort(keys->begin(),keys->begin()+k,keys->end());
        for (std::size_t i=0;i<row.size();++i) {
            const auto v=row[i];
            // Singleton external members cannot be in another group row.
            // The smallest four other degrees are the easiest to pass.
            U maybe=0,guaranteed=0;
            for (std::size_t z=0;z<k;++z) {
                if (i!=z && degree[v]-private_count[i]>=required(v,row[z])) ++maybe;
                const auto tail=row.size()-1-z;
                if (tail!=i && degree[v]+degree[row[tail]]>=x.universe+required(v,row[tail]))
                    ++guaranteed;
            }
            if (!maybe) {
                ++x.isolated;
                check(!sources[v].inside.positive,"singleton proof lost an internal edge");
                x.isolated_in.add(sources[v].inside);
            }
            if (sources[v].seed || degree[v]<mu) continue;
            U positives=0,possible=0,shared=0;
            // Upper-bound key of the source (the upper array was reordered).
            const auto p=eps.numerator,q=eps.denominator;
            const U gamma=q<=10000 ? (2*p*p*degree[v])/(p*p+q*q) : 0;
            const I score=2*loss[i]-extra[i]+I(gamma);
            for (std::size_t z=0;z<k;++z) {
                const auto j=lower[z].second;
                if (i!=j && I(x.base)-loss[i]-loss[j]>=I(required(v,row[j]))) ++positives;
                if (upper[z].second!=i && score+upper[z].first<=2*I(x.base)) ++possible;
                if (i!=z && x.covered>=required(v,row[z])) ++shared;
            }
            const bool yes=positives>=mu-1 || shared>=mu-1;
            const bool no=1+possible+degree[v]-x.g<mu;
            const bool yes1=shared>=mu-1 || guaranteed>=mu-1;
            const bool no1=1+maybe+degree[v]-x.g<mu;
            check(!yes1 || result.is_core[v],"invalid one-pass core proof");
            check(!no1 || !result.is_core[v],"invalid one-pass noncore proof");
            x.one_core+=yes1;
            x.one_noncore+=no1;
            if (yes1 || no1) x.one_out.add(sources[v].outside);
            check(!yes || result.is_core[v],"invalid bulk core proof");
            check(!no || !result.is_core[v],"invalid bulk noncore proof");
            x.positive+=shared>=mu-1;
            x.cheap_core+=yes;
            x.cheap_noncore+=no;
            if (yes || no) x.early_outside.add(sources[v].outside);
        }
        return x;
    }

    void finish(const PscanOnFliResult& result,const std::filesystem::path& dir) {
        check(qualification.pairs==stats.qualify_checks && qualification.cache==stats.qualify_predicates &&
              qualification.prefix==stats.qualify_prefix_reads && qualification.full==stats.qualify_full_checks &&
              qualification.mask==stats.qualify_predicates+stats.mask.qualify_rejects,
              "trace counters disagree with baseline");
        std::vector<Id> heads(index.center_count(),none),next(sources.size(),none);
        // Lists and group iteration in increasing degree/ID order, as in Python.
        for (auto it=order.rbegin();it!=order.rend();++it) {
            const Id w=sources[*it].anchor;
            if (w==none) continue;
            next[*it]=heads[w];
            heads[w]=*it;
        }
        for (const auto label : {"all","eligible","linear","packed","exact_cost","proof","one_pass","opportunity"}) {
            collect(totals[label],Group{});
            totals[label]["groups"]=0;
        }
        for (Id u:order) {
            const auto w=sources[u].anchor;
            if (w==none || heads[w]!=u || next[u]==none) continue;
            std::vector<Id> row;
            for (Id v=u;v!=none;v=next[v]) row.push_back(v);
            const auto x=analyze(row,result);
            collect(totals["all"],x);
            const unsigned size_band=x.g<5 ? 0 : x.g<16 ? 1 : x.g<64 ? 2 : x.g<256 ? 3 : 4;
            const unsigned load_band=x.packed<=x.g ? 0 : x.packed<=8*x.g ? 1 : x.packed<=64*x.g ? 2 : 3;
            const unsigned density_band=x.pending==0 ? 0 : x.pending*2<x.g ? 1 : 2;
            collect(bands[{size_band,load_band,density_band}],x);
            if (x.g<mu || !x.pending) continue;
            collect(totals["eligible"],x);
            const U first=x.common+x.external, second=2*x.exceptions+(mu+1)*x.classes*x.classes;
            const U cap=std::min(budget,x.g*(x.g-1));
            if (first<=cap) {
                budget-=first;
                if (second<=cap-first) {
                    budget-=second;
                    collect(totals["linear"],x);
                }
            }
            const U packed=x.common+2*x.packed;
            if (packed<=x.g*(x.g-1) && second<=x.g*(x.g-1)-packed)
                collect(totals["packed"],x);
            // Pre-trace choices only. No answer, measured counter or time
            // from the baseline enters these two cost screens.
            if (x.mask_limit && packed<=32*x.mask_limit && second<=32*x.mask_limit-packed)
                collect(totals["exact_cost"],x);
            if (x.mask_limit && packed+x.adjust+2*mu*x.g<=32*x.mask_limit)
                collect(totals["proof"],x);
            if (x.mask_limit && x.common+x.packed+2*mu*x.g<=32*x.mask_limit)
                collect(totals["one_pass"],x);
            if (x.inside.cache || x.early_outside.cache) collect(totals["opportunity"],x);
        }
        check(totals["all"]["in_pairs"]==all_inside.pairs &&
              totals["all"]["in_cache"]==all_inside.cache,"group assignment mismatch");
        std::ofstream out(dir/"groups.tsv");
        out.exceptions(std::ios::badbit|std::ios::failbit);
        out<<"scope\tsize_band\tload_band\tpending_band";
        for (const auto& v:totals.at("all")) out<<'\t'<<v.first;
        out<<'\n';
        auto emit=[&](const std::string& name,int a,int b,int c,const Totals& t) {
            out<<name<<'\t'<<a<<'\t'<<b<<'\t'<<c;
            for (const auto& v:totals.at("all")) out<<'\t'<<t.at(v.first);
            out<<'\n';
        };
        for (const auto& entry:totals) emit(entry.first,-1,-1,-1,entry.second);
        for (const auto& entry:bands) {
            const auto [g,l,p]=entry.first;
            emit("band",g,l,p,entry.second);
        }
        Totals data;
        add_work(data,"q",qualification);
        add_work(data,"cross",all_cross);
        add_work(data,"floor",floor);
        add_work(data,"local",local);
        for (const auto& v:data) std::cout<<v.first<<'='<<v.second<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        using namespace hinscan;
        if (argc!=6 || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a8 base.bri path epsilon 5 output");
        const auto graph=HinGraph::load_binary(argv[1]);
        const auto path=parse_meta_path(graph,argv[2]);
        if (path.size()<3 || path.size()%2==0 || !std::equal(path.begin(),path.end(),path.rbegin()))
            throw std::invalid_argument("symmetric path required");
        for (std::size_t p=1;p<path.size();++p)
            if (path[p]==path[p-1]) throw std::invalid_argument("inverse cross-type relations required");
        const auto eps=SimilarityThreshold::parse(argv[3]);
        if (!eps.numerator || eps.numerator>eps.denominator)
            throw std::invalid_argument("epsilon must be in (0,1]");
        const auto index=FactorIndex::build(graph,path);
        if (index.vertex_count()<mu) throw std::invalid_argument("need at least 5 targets");
        OrderedStats stats;
        Audit audit(index,eps,stats);
        auto observe=[&](Id u,Id v,OrderedPhase phase,bool yes){ audit.observe(u,v,phase,yes); };
        const auto result=run_ordered_scan(index,eps,mu,32ULL<<20,stats,observe,
                                OrderedBounds::Duplicate,MaskMode::Fixed1024,Ablation::NoEndpoint);
        write_pscan_on_fli_results(argv[5],argv[3],mu,result);
        audit.finish(result,argv[5]);
        std::cout<<"algorithm=a8_opportunity\nqualify_checks="<<stats.qualify_checks
                 <<"\nqualify_predicates="<<stats.qualify_predicates
                 <<"\nmask_qualify_rejects="<<stats.mask.qualify_rejects
                 <<"\nqualify_prefix_reads="<<stats.qualify_prefix_reads
                 <<"\nqualify_full_checks="<<stats.qualify_full_checks
                 <<"\nexact_similarity_checks="<<result.stats.exact_similarity_checks
                 <<"\nwitness_entries_read="<<result.stats.adaptive_cache.witness_entries_read
                 <<"\ntarget_vertices="<<index.vertex_count()<<"\nall_passed=1\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr<<"diagnose_v3a8: "<<ex.what()<<'\n';
        return 1;
    }
}
