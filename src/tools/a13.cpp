#include "index/A13Certificate.h"
#include "scan/OrderedScan.h"
#include <iomanip>

namespace {
using namespace hinscan;
using namespace hinscan::a13;

U number(const std::string& s) {
    check(!s.empty() && s.find_first_not_of("0123456789")==std::string::npos,"invalid integer");
    return std::stoull(s);
}
Id minimum(const std::string& text) {
    U value=number(text);
    check(value>=2 && value<=none,"mu and M must be in [2,2^32-1]");
    return Id(value);
}
std::vector<Id> parse(const HinGraph& graph,const std::string& name) {
    const auto path=parse_meta_path(graph,name);
    check(path.size()%2==1 && std::equal(path.begin(),path.end(),path.rbegin()),"symmetric path required");
    for (std::size_t i=1;i<path.size();++i)
        check(path[i-1]!=path[i],"cross-type steps required");
    return path;
}

// Plan without relying on user query parameters. The per-view pair limit
// (if supplied at build time) is checked after equivalence-class compression.
void plan(const HinGraph& graph) {
    struct Step {
        Id a,b;
        const std::vector<std::vector<Id>> *forward,*reverse;
    };
    std::vector<Step> steps;
    for (const auto& r:graph.relations()) if (r.source_type!=r.target_type && r.loaded_edge_count) {
        steps.push_back({r.source_type,r.target_type,&r.forward,&r.reverse});
        steps.push_back({r.target_type,r.source_type,&r.reverse,&r.forward});
    }
    auto type=[&](Id v){return graph.vertex_types()[v].name;};
    for (const auto& r:steps) {
        const auto prefix=type(r.a)+"-"+type(r.b);
        U length=0,best=0;
        for (const auto& p:*r.reverse) length+=p.size();
        Id selected=none;
        for (const auto& s:steps) if (r.b==s.a && r.a!=s.b) {
            U work=0;
            for (std::size_t y=0;y<r.reverse->size();++y)
                work+=U((*r.reverse)[y].size())*(*s.forward)[y].size();
            if (work && work<=length && (work>best || (work==best && s.b<selected))) {
                selected=s.b;best=work;
            }
        }
        std::cout<<prefix<<'-'<<type(r.a)<<'\t'<<length<<'\n';
        if (selected!=none)
            std::cout<<prefix<<'-'<<type(selected)<<'-'<<type(r.b)<<'-'<<type(r.a)<<'\t'<<best<<'\n';
    }
}

void build(int argc,char** argv) {
    check(argc>=7 && argc<=12,"usage: a13 build BRI PATH M owner|raw|hybrid FILE [pair_limit [original|grouped|cost|auto [32|64|256 [cache_mode [budget_bytes]]]]]");
    const auto start=Clock::now();
    const Id m=minimum(argv[4]);
    const std::string name=argv[3],label=argv[5];
    const auto mode=label=="owner"?Mode::Owner:label=="raw"?Mode::Raw:Mode::Hybrid;
    check(label=="owner" || label=="raw" || label=="hybrid","bad layout");
    const std::string order=argc>=9?argv[8]:"original";
    check(order=="original" || order=="grouped" || order=="cost" || order=="auto","bad build order");
    const auto schedule=order=="grouped"?BuildOrder::Grouped:order=="cost"?BuildOrder::GroupedCost:
                        order=="auto"?BuildOrder::Auto:BuildOrder::Original;
    check(!fs::exists(argv[6]),"choose a new certificate file");
    const auto graph=HinGraph::load_binary(argv[2]);
    const auto path=parse(graph,name);
    const auto loaded=Clock::now();
    auto f=FactorIndex::build(graph,path);
    const auto ready=Clock::now();
    BuildStats b;
    const auto width=argc>=10?number(argv[9]):WIDTH;
    check(width==32 || width==64 || width==256,"invalid source block width");
    const std::string option=argc>=11?argv[10]:"off";
    CacheMode cache=CacheMode::Off;
    if (option=="cache32") cache=CacheMode::Classic;
    else if (option=="cache16") cache=CacheMode::Compact;
    else if (option=="adaptive") cache=CacheMode::Adaptive;
    else if (option=="rank") cache=CacheMode::Rank;
    else if (option=="benefit") cache=CacheMode::Benefit;
    else check(option=="off","unknown cache mode");
    const U budget=argc==12?number(argv[11]):64ULL<<20;
    const auto index=Certificate::build(f,name,m,mode,b,argc>=8?number(argv[7]):0,schedule,unsigned(width),
                                        cache,budget);
    const auto built=Clock::now();
    index.save(argv[6]);
    const auto saved=Clock::now();
    auto diff=[](auto x,auto y){return std::chrono::duration<double,std::milli>(x-y).count();};
    if (cache!=CacheMode::Off) {
        const auto& s=b.cache;
        std::cout<<"cache_mode="<<option<<"\ncache_budget="<<budget<<"\ncache_bytes="<<s.bytes
                 <<"\ncache_fallback="<<s.fallback<<"\ncache_plan_ms="<<s.plan_ms<<"\nfill_ms="<<s.fill_ms
                 <<"\ncache_rows="<<s.rows<<"\nrank_rows="<<s.ranked<<"\ncache_selection="<<s.selection
                 <<"\ncache_hits="<<s.hits<<"\nsaved_items="<<s.items<<"\ninsert_words="<<s.insert_words
                 <<"\nrestore_words="<<s.restore_words<<"\nlocator_words="<<s.locator_words
                 <<"\noriginal_restore_words="<<s.expected_words<<"\nshort_probes="<<s.short_probes
                 <<"\ndirect_hits="<<s.direct<<"\nbinary_hits="<<s.binary<<"\nlocator_hits="<<s.locator
                 <<"\nrestore_hits="<<s.restore<<"\nindex_hits="<<s.indexed<<'\n';
    }
    std::cout<<"build_order="<<order<<"\nselected_order="<<b.selected
             <<"\nblock_width="<<b.width<<"\nscratch_bytes="<<b.scratch_bytes
             <<"\nplan_ms="<<b.plan_ms<<"\nleft_ms="<<b.left_ms
             <<"\ncontains_ms="<<b.contains_ms<<"\nright_ms="<<b.right_ms
             <<"\nintersection_ms="<<b.intersection_ms<<"\ntop_ms="<<b.top_ms
             <<"\nright_items="<<b.right_items<<"\nexternal_pairs="<<b.external
             <<"\nlocal_pairs="<<b.local_pairs<<"\ncommon_sum="<<b.common_sum<<'\n';
    if (schedule==BuildOrder::Auto) for (unsigned k=0;k<b.estimates.size();++k)
        std::cout<<"predicted_items_"<<k<<"="<<b.estimates[k].items
                 <<"\npredicted_builds_"<<k<<"="<<b.estimates[k].builds<<'\n';
    std::cout<<"algorithm=a13_build\nlayout="<<label<<"\nmaximum="<<m
             <<"\nvertices="<<index.of.size()<<"\nclasses="<<b.classes
             <<"\nprojected_edges="<<b.original_edges<<"\nclass_pairs="<<b.pairs
             <<"\ncontainment="<<b.containment<<"\nright_builds="<<b.rights<<"\nprobes="<<b.probes
             <<"\nprotected_edges="<<b.protected_edges<<"\nresidual="<<b.residual
             <<"\nforest="<<b.forest<<"\nbatches="<<b.batches<<"\nstored_edges="<<index.edges.size()
             <<"\nedge_bytes="<<12*index.edges.size()<<"\nrole_bytes="<<4*index.roles.size()
             <<"\nindex_bytes="<<fs::file_size(argv[6])<<"\nload_ms="<<diff(loaded,start)
             <<"\nfli_ms="<<diff(ready,loaded)<<"\nclasses_ms="<<b.classes_ms<<"\nlayout_ms="<<b.layout_ms
             <<"\ndegrees_ms="<<b.degrees_ms<<"\nscore_and_top_ms="<<b.scoring_ms
             <<"\nforest_ms="<<b.forest_ms<<"\npack_ms="<<b.pack_ms
             <<"\ncompute_ms="<<diff(built,loaded)<<"\nwrite_ms="<<diff(saved,built)
             <<"\nbuild_total_ms="<<diff(saved,start)<<'\n';
}

void shrink(int argc,char** argv) {
    check(argc==5,"usage: a13 shrink COMPLETE_FILE TARGET_M NEW_FILE");
    const Id target=minimum(argv[3]);
    check(!fs::exists(argv[4]),"choose a new certificate file");
    const auto start=Clock::now();
    auto index=Certificate::load(argv[2]);
    const auto source=index.maximum;
    const auto loaded=Clock::now();
    BuildStats b;
    index.shrink(target,b);
    const auto built=Clock::now();
    index.save(argv[4]);
    const auto total=ms(start);
    std::cout<<"algorithm=a14_shrink\nsource_maximum="<<source<<"\nmaximum="<<target
             <<"\nreplayed_edges="<<b.pairs<<"\nprotected_edges="<<b.protected_edges
             <<"\nresidual="<<b.residual<<"\nforest="<<b.forest
             <<"\nstored_edges="<<index.edges.size()<<"\nindex_bytes="<<fs::file_size(argv[4])
             <<"\nload_ms="<<std::chrono::duration<double,std::milli>(loaded-start).count()
             <<"\ncompute_ms="<<std::chrono::duration<double,std::milli>(built-loaded).count()
             <<"\nbuild_total_ms="<<total<<'\n';
}

void query(int argc,char** argv,bool extend) {
    check(argc==7 || argc==8,"usage: a13 query FILE PATH EPS MU OUTPUT [fallback.bri]");
    const auto start=Clock::now();
    const std::string path=argv[3],epsilon=argv[4];
    const auto eps=SimilarityThreshold::parse(epsilon);
    const Id mu=minimum(argv[5]);
    Certificate index;
    if (fs::exists(argv[2])) index=Certificate::load(argv[2]);
    const bool hit=index.path==path && index.covers(mu,extend);
    QueryStats stats;
    PscanOnFliResult result;
    double load=ms(start),compute=0;
    if (hit) {
        auto begin=Clock::now();
        result=index.query(eps,mu,stats,extend);
        compute=ms(begin);
    } else {
        check(argc==8,"index missing, path mismatch or mu exceeds limit; supply matching BRI to fall back");
        index=Certificate{};
        const auto graph=HinGraph::load_binary(argv[7]);
        const auto parsed=parse(graph,path);
        load=ms(start);
        auto begin=Clock::now();
        const auto f=FactorIndex::build(graph,parsed);
        OrderedStats ordered;
        result=run_ordered_scan(f,eps,mu,32ULL<<20,ordered,{},OrderedBounds::Duplicate,
                                MaskMode::Fixed1024,mu==5?Ablation::NoEndpoint:Ablation::Full);
        compute=ms(begin);
    }
    auto output=Clock::now();
    write_pscan_on_fli_results(argv[6],epsilon,mu,result);
    const auto write=ms(output),total=ms(start);
    std::cout<<"algorithm="<<(hit?(extend?"a14_query":"a13_query"):"a5_fallback")<<"\nmu="<<mu<<"\nload_ms="<<load
             <<"\nvotes_ms="<<stats.votes_ms<<"\nconnect_ms="<<stats.connect_ms
             <<"\nborder_ms="<<stats.border_ms<<"\nroles_expand_ms="<<stats.roles_ms
             <<"\nactive_edges="<<stats.active_edges<<"\ncore_vertices="<<result.stats.core_vertices
             <<"\nclusters="<<result.stats.clusters<<"\nonline_compute_ms="<<compute
             <<"\noutput_write_ms="<<write<<"\nonline_with_output_ms="<<total<<'\n';
}
} // namespace

int main(int argc,char** argv) {
    try {
        std::cout<<std::setprecision(12);
        const std::string action=argc>1?argv[1]:"";
        if (action=="build") build(argc,argv);
        else if (action=="shrink") shrink(argc,argv);
        else if (action=="query" || action=="query-plus") query(argc,argv,action=="query-plus");
        else if (action=="plan" && argc==3) plan(HinGraph::load_binary(argv[2]));
        else if (action=="project" && argc==5) {
            const auto graph=HinGraph::load_binary(argv[2]);
            const auto path=parse(graph,argv[3]);
            MaterializationStats s;
            const auto adj=materialize_symmetric_meta_path(graph,path,&s);
            write_pscan_binary(argv[4],adj);
            std::cout<<"materialize_ms="<<s.materialization_milliseconds
                     <<"\nprojected_edges="<<s.undirected_edges<<'\n';
        } else throw std::invalid_argument("usage: a13 plan BRI | build ... | shrink ... | query ... | query-plus ... | project BRI PATH OUTPUT");
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
