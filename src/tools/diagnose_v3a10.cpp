// A10: run independent qualifications on the same read-only FLI.
// Replaying each arm from a fresh cache is essential: skipped requests
// can move prefix work to later pairs and change eviction decisions.
#include "hin/HinGraph.h"
#include "scan/OrderedScan.h"
#include "scan/ProbeAudit.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>

namespace hinscan {
namespace {
using Id=VertexId;
using U=std::uint64_t;
using Clock=std::chrono::steady_clock;
__extension__ using Wide=unsigned __int128;
constexpr unsigned bins=1024;
enum class Arm { Fixed, Degree, Collision, Split };
constexpr const char* names[]={"fixed","degree","collision","split"};

void require(bool ok,const char* reason) {
    if (!ok) throw std::logic_error(reason);
}
double millis(Clock::time_point start) {
    return std::chrono::duration<double,std::milli>(Clock::now()-start).count();
}
unsigned bucket(Id v) {
    std::uint32_t h=v+20261225U;
    h=(h^(h>>16))*0x7feb352dU;
    h=(h^(h>>15))*0x846ca68bU;
    return (h^(h>>16))&1023U;
}
unsigned pop(U x) { return __builtin_popcountll(x); }

struct Mask {
    std::array<U,17> words{};
    void mark(unsigned code) {words[code/64]|=U{1}<<(code%64);}
    void merge(const Mask& m) {
        for (unsigned k=0;k<17;++k) words[k]|=m.words[k];
    }
};

struct Layout {
    const FactorIndex& f;
    Arm arm;
    std::vector<Mask> masks;
    std::vector<unsigned short> occupancy; // occupied bucket counts
    std::vector<Id> outside;
    U selected=0, entries=0, writes=0;
    double select_ms=0,build_ms=0;

    Layout(const FactorIndex& index,Arm mode):f(index),arm(mode) {
        if (arm==Arm::Fixed) return;
        auto start=Clock::now();
        const auto n=f.vertex_count();
        std::vector<unsigned> codes(n);
        std::vector<Id> order(n);
        std::iota(order.begin(),order.end(),Id{0});
        for (Id v:order) codes[v]=bucket(v);
        std::sort(order.begin(),order.end(),[&](Id i,Id j){
            return f.degree(i)!=f.degree(j) ? f.degree(i)>f.degree(j) : i<j;
        });
        const auto budget=std::min<U>(64,n/4);
        if (arm==Arm::Split) {
            // At most one balanced split per original bucket.
            std::array<U,bins> left{},right{};
            std::vector<bool> moved(n);
            for (Id x:order) {
                const auto b=codes[x];
                moved[x]=left[b]>right[b];
                (moved[x]?right[b]:left[b])+=f.degree(x);
            }
            std::array<unsigned,bins> labels{};
            std::iota(labels.begin(),labels.end(),0U);
            auto gain=[&](unsigned b) {return Wide(left[b])*right[b];};
            std::sort(labels.begin(),labels.end(),[&](unsigned a,unsigned b){
                return gain(a)!=gain(b)?gain(a)>gain(b):a<b;
            });
            std::array<unsigned,bins> mapping{};
            for (unsigned b:labels) {
                if (selected==budget || !gain(b)) break;
                mapping[b]=bins+selected++;
            }
            for (Id x:order) if (moved[x] && mapping[codes[x]]) codes[x]=mapping[codes[x]];
        } else {
            if (arm==Arm::Collision) {
                std::array<U,bins> sums{};
                std::vector<Wide> gain(n);
                for (Id x:order) sums[codes[x]]+=f.degree(x);
                for (Id x:order)
                    gain[x]=Wide(f.degree(x))*(sums[codes[x]]-=f.degree(x));
                // Equal gains retain the descending degree / ascending ID order.
                std::stable_sort(order.begin(),order.end(),[&](Id a,Id b){return gain[a]>gain[b];});
            }
            for (;selected<budget;++selected) codes[order[selected]]=bins+selected;
        }
        select_ms=millis(start);
        start=Clock::now();
        masks.resize(n);
        occupancy.resize(n);
        if (arm!=Arm::Split) outside.resize(f.center_count());
        for (Id v=0;v<n;++v) masks[v].mark(codes[v]);
        for (Id w=0;w<f.center_count();++w) {
            const auto& row=f.posting(w);
            if (row.empty()) continue;
            Mask m;
            for (Id v:row) m.mark(codes[v]);
            if (arm!=Arm::Split) outside[w]=Id(row.size()-pop(m.words[16]));
            for (Id v:row) masks[v].merge(m);
            entries+=row.size();
            writes+=17*row.size();
        }
        for (Id v=0;v<n;++v) {
            unsigned size=0;
            for (auto word:masks[v].words) size+=pop(word);
            require(size<=f.degree(v),"mask larger than closed degree");
            occupancy[v]=static_cast<unsigned short>(size);
        }
        build_ms=millis(start);
    }
    U bytes() const {
        return masks.size()*sizeof(Mask)+occupancy.size()*sizeof(unsigned short)+outside.size()*sizeof(Id);
    }
};

struct Pair {
    Id u,v;
    U reads,stream;
    bool yes;
};
struct Counter {
    U pairs=0,prefix=0,stream=0,full=0;
    void add(U p,U s,U f) {++pairs;prefix+=p;stream+=s;full+=f;}
};

class Audit final: public ProbeAudit {
    const Layout& layout;
    std::vector<Pair>& base;
    std::size_t cursor=0;
    U need_yes=0,need_no=0,prev_prefix=0,prev_stream=0,prev_full=0;
    bool cut=false;
public:
    Counter bands[2][4]{};
    U accepts=0,rejects=0,credited=0,credited_stream=0,word_reads=0,tag_checks=0;
    U prefix=0,stream=0,full=0,streams=0,positive=0;
    Audit(const Layout& m,std::vector<Pair>& original):layout(m),base(original) {
        require(!current,"nested audit");
        current=this;
    }
    ~Audit() override {current=nullptr;}

    bool filter(Id u,Id v,U t,U largest,U old,const std::vector<Id>& tags,bool& yes) override {
        require(largest>0 && largest<t && old>=t,"invalid baseline gap");
        need_yes=t-largest;
        need_no=old-t+1;
        cut=false;
        if (layout.arm==Arm::Fixed) return false;
        const auto& f=layout.f;
        const bool split=layout.arm==Arm::Split;
        // A selected ID can improve a directional bound by at most one.
        // A binary split can also add at most one exclusive child per bucket.
        if ((split || need_yes>layout.selected) && need_no>layout.selected) return false;
        const auto& a=layout.masks[u].words;
        const auto& b=layout.masks[v].words;
        const U tail=pop(a[16]&b[16]);
        word_reads+=2;
        if (!split && tail>=need_yes) {
            for (Id w:f.witnesses(v)) {
                ++tag_checks;
                if (tags[w]==u && tail+layout.outside[w]>=t) {
                    yes=true;
                    ++accepts;
                    return cut=true;
                }
            }
        }
        if (need_no>layout.selected) return false;
        U common=tail;
        for (unsigned i=0;i<16;++i) common+=pop(a[i]&b[i]);
        word_reads+=32;
        const U upper=common+std::min(f.degree(u)-layout.occupancy[u],f.degree(v)-layout.occupancy[v]);
        require(upper<=old && old-upper<=layout.selected,"invalid mask refinement");
        if (upper>=t) return false;
        yes=false;
        ++rejects;
        return cut=true;
    }

    void record(Id u,Id v,bool yes,const ExactNeighborhoodCacheStats& c) override {
        const U p=c.witness_entries_read-prev_prefix;
        const U s=c.streaming_posting_entries-prev_stream;
        const U all=c.list_checks+c.bitmap_checks+c.streaming_checks;
        const U delta=all-prev_full;
        prev_prefix=c.witness_entries_read;
        prev_stream=c.streaming_posting_entries;
        prev_full=all;
        streams=c.streaming_checks;
        require(delta<=1 && (!cut || !(p||s||delta)),"unexpected work on a skipped request");
        prefix+=p;
        stream+=s;
        full+=delta;
        positive+=yes;
        const auto need=yes?need_yes:need_no;
        if (layout.arm==Arm::Fixed) {
            base.push_back({u,v,p,s,yes});
            const unsigned band=need<=16?0:need<=64?1:need<=256?2:3;
            bands[yes][band].add(p,s,delta);
        } else {
            require(cursor<base.size(),"extra request");
            const auto& r=base[cursor];
            require(u==r.u && v==r.v && yes==r.yes,"qualification order or verdict changed");
            if (cut) {
                require(need<=layout.selected,"budget exceeded");
                credited+=r.reads;
                credited_stream+=r.stream;
            }
        }
        ++cursor;
    }
    void verify(const OrderedStats& s) const {
        require(cursor==base.size() && cursor==s.qualify_predicates+accepts+rejects,
                "incomplete qualification trace");
        require(s.qualify_prefix_reads==prefix && s.qualify_full_checks==full,"counter mismatch");
    }
};

void report(const FactorIndex& index,const SimilarityThreshold& eps,const std::string& epsilon,
            const std::filesystem::path& dir,bool zero) {
    std::filesystem::create_directories(dir);
    std::ofstream gaps(dir/"gaps.tsv"),runs(dir/"runs.tsv");
    gaps.exceptions(std::ios::failbit|std::ios::badbit);
    runs.exceptions(std::ios::failbit|std::ios::badbit);
    gaps<<"answer\tband\trequests\tprefix_reads\tstream_entries\tfull\n";
    runs<<"mode\tselected\tselect_ms\tbuild_ms\trefined_bytes\tbuild_entries\tbuild_or_words"
        <<"\tread_words\ttag_checks\taccepted\trejected\tcredited_prefix\tcredited_stream"
        <<"\trequests\tpositive\tremaining\tprefix_calls\tprefix_reads\tfull\tstreams\tstream_entries"
        <<"\tall_prefix\tall_stream\tall_generated\tall_activations\tall_evictions\tall_intersection_units\n";
    std::vector<Pair> base;
    PscanOnFliResult reference;
    for (Arm arm:{Arm::Fixed,Arm::Degree,Arm::Collision,Arm::Split}) {
        Layout layout(index,arm);
        Audit audit(layout,base);
        OrderedStats stats;
        auto result=run_ordered_scan(index,eps,5,zero?0:(32ULL<<20),stats,{},
                     OrderedBounds::Duplicate,MaskMode::Fixed1024,Ablation::NoEndpoint);
        audit.verify(stats);
        const auto& c=result.stats.adaptive_cache;
        runs<<names[static_cast<unsigned>(arm)]<<'\t'<<layout.selected<<'\t'<<layout.select_ms
            <<'\t'<<layout.build_ms<<'\t'<<layout.bytes()<<'\t'<<layout.entries<<'\t'<<layout.writes
            <<'\t'<<audit.word_reads<<'\t'<<audit.tag_checks<<'\t'<<audit.accepts<<'\t'<<audit.rejects
            <<'\t'<<audit.credited<<'\t'<<audit.credited_stream<<'\t'<<base.size()<<'\t'<<audit.positive
            <<'\t'<<stats.qualify_predicates<<'\t'<<stats.qualify_prefix_checks<<'\t'<<audit.prefix
            <<'\t'<<audit.full<<'\t'<<audit.streams<<'\t'<<audit.stream<<'\t'<<c.witness_entries_read
            <<'\t'<<c.streaming_posting_entries<<'\t'<<c.posting_entries<<'\t'<<c.activation_calls
            <<'\t'<<c.evictions<<'\t'<<c.intersection_units<<'\n';
        if (arm!=Arm::Fixed) {
            require(result.is_core==reference.is_core && result.core_cluster==reference.core_cluster &&
                    result.noncore_clusters==reference.noncore_clusters && result.roles==reference.roles,
                    "clustering output changed");
            continue;
        }
        const char* bands[]={"1-16","17-64","65-256","257+"};
        for (unsigned yes=0;yes<=1;++yes) for (unsigned i=0;i<4;++i) {
            const auto& row=audit.bands[yes][i];
            gaps<<yes<<'\t'<<bands[i]<<'\t'<<row.pairs<<'\t'<<row.prefix<<'\t'<<row.stream<<'\t'<<row.full<<'\n';
        }
        write_pscan_on_fli_results(dir.string(),epsilon,5,result);
        std::cout<<"algorithm=a10_selection\ncache_budget_mib="<<(zero?0:32)
                 <<"\nqualify_checks="<<stats.qualify_checks
                 <<"\nqualify_predicates="<<stats.qualify_predicates
                 <<"\nmask_qualify_rejects="<<stats.mask.qualify_rejects
                 <<"\nqualify_prefix_checks="<<stats.qualify_prefix_checks
                 <<"\nqualify_prefix_reads="<<stats.qualify_prefix_reads
                 <<"\nqualify_full_checks="<<stats.qualify_full_checks
                 <<"\nexact_similarity_checks="<<result.stats.exact_similarity_checks
                 <<"\nwitness_entries_read="<<c.witness_entries_read
                 <<"\nadaptive_streaming_checks="<<c.streaming_checks
                 <<"\nadaptive_streaming_entries="<<c.streaming_posting_entries
                 <<"\ntarget_vertices="<<index.vertex_count()
                 <<"\nincidences="<<index.stats().half_path_incidences
                 <<"\nbase_mask_bytes="<<stats.mask.data_bytes+stats.mask.meta_bytes
                 <<"\ntrace_bytes="<<sizeof(Pair)*base.capacity()<<'\n';
        reference=std::move(result);
    }
    runs.close();
    gaps.close();
    std::cout<<"all_passed=1\n";
}
} // namespace
} // namespace hinscan

int main(int argc,char** argv) {
    using namespace hinscan;
    try {
        const bool zero=argc==7 && std::string(argv[6])=="--zero-cache";
        if ((argc!=6 && !zero) || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a10 base.bri path epsilon 5 output [--zero-cache]");
        const auto graph=HinGraph::load_binary(argv[1]);
        const auto path=parse_meta_path(graph,argv[2]);
        if (path.size()<3 || path.size()%2==0 || !std::equal(path.begin(),path.end(),path.rbegin()))
            throw std::invalid_argument("symmetric path required");
        for (std::size_t p=1;p<path.size();++p)
            if (path[p]==path[p-1]) throw std::invalid_argument("inverse cross-type relations required");
        const auto eps=SimilarityThreshold::parse(argv[3]);
        const auto index=FactorIndex::build(graph,path);
        if (index.vertex_count()<5) throw std::invalid_argument("at least five targets required");
        report(index,eps,argv[3],argv[5],zero);
        return 0;
    } catch (const std::exception& ex) {
        std::cerr<<ex.what()<<'\n';
        return 1;
    }
}
