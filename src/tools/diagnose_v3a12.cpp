// Pressure history, independent of changes to the actual vote schedule.
#include "hin/HinGraph.h"
#include "scan/DeferredAudit.h"
#include "scan/PressureAudit.h"
#include <filesystem>
#include <fstream>
#include <iostream>

namespace hinscan {
namespace {
using D=DeferredAudit;
using A=PressureAudit;
using U=std::uint64_t;
struct Arm { D::Mode schedule; A::Policy gate; };
constexpr const char* schedules[]={"fixed","noncore","all","lazy","pending"};
constexpr const char* policies[]={"original","force","evict","credit"};
constexpr Arm arms[]={
    {D::Fixed,A::Original},{D::Fixed,A::Force},{D::Fixed,A::Evict},{D::Fixed,A::Credit},
    {D::All,A::Original},{D::Lazy,A::Original},{D::Lazy,A::Force},{D::Lazy,A::Evict},
    {D::Lazy,A::Credit},{D::Pending,A::Original}
};

void report(const FactorIndex& index,const SimilarityThreshold& eps,const std::string& epsilon,
            const std::filesystem::path& dir,U bytes) {
    std::filesystem::create_directories(dir);
    std::ofstream gates(dir/"gates.tsv"),runs(dir/"runs.tsv");
    for (auto* out:{&gates,&runs}) out->exceptions(std::ios::failbit|std::ios::badbit);
    gates<<"schedule\tpolicy\tphase\teviction_gate\tratio_gate\tcalls\tfirst\tfirst_hits\tfirst_misses"
         <<"\tfirst_evictions\tresident\tenabled\tdecided\treads\tfull\tstream\tgenerated\tunits"
         <<"\tright_hits\tright_misses\n";
    runs<<"schedule\tpolicy\trequests\tequal\tmemo\tcalls\tfirst_pressure\ttransitions\tlongest_blocked"
        <<"\textra\tearned\tspent\thits\tmisses\tevictions\tactivations\tprefix_calls\tprefix_reads"
        <<"\tfull\tstreams\tstream_entries\tgenerated\tintersection_units\tqualify_requests"
        <<"\tqualify_reads\tqualify_full\tqueued\tlate_check\tpeak_cache_bytes\n";
    PscanOnFliResult reference;
    for (auto arm:arms) {
        const auto* schedule=schedules[arm.schedule];
        const auto* policy=policies[arm.gate];
        std::cerr<<"[A12] "<<schedule<<" / "<<policy<<'\n';
        D d(arm.schedule,index.vertex_count(),0);
        A p(arm.gate);
        OrderedStats stats;
        auto result=run_ordered_scan(index,eps,5,bytes,stats,{},
                     OrderedBounds::Duplicate,MaskMode::Fixed1024,Ablation::NoEndpoint);
        d.verify(stats,result.stats);
        const auto& c=result.stats.adaptive_cache;
        const U full=c.list_checks+c.bitmap_checks+c.streaming_checks;
        D::check(!p.invalid && p.spent<=p.earned,"credit or fallback mismatch");
        D::check(p.calls+c.equal_factor_checks+c.pair_bound_hits==result.stats.exact_similarity_checks,
                 "gate reach mismatch");
        D::check(c.hits+c.misses==c.activation_calls+full,"cache access mismatch");
        for (unsigned phase=0;phase<2;++phase) for (unsigned k=0;k<4;++k) {
            const auto& b=p.bins[phase][k];
            gates<<schedule<<'\t'<<policy<<'\t'<<(phase?"post":"qualify")<<'\t'<<(k/2)<<'\t'<<(k%2)
                 <<'\t'<<b.calls<<'\t'<<b.first<<'\t'<<b.first_hits<<'\t'<<b.first_misses
                 <<'\t'<<b.first_evictions<<'\t'<<b.resident<<'\t'<<b.enabled<<'\t'<<b.decided
                 <<'\t'<<b.reads<<'\t'<<b.full<<'\t'<<b.stream<<'\t'<<b.generated<<'\t'<<b.units
                 <<'\t'<<b.right_hits<<'\t'<<b.right_misses<<'\n';
        }
        runs<<schedule<<'\t'<<policy<<'\t'<<result.stats.exact_similarity_checks<<'\t'<<c.equal_factor_checks
            <<'\t'<<c.pair_bound_hits<<'\t'<<p.calls<<'\t'<<p.first_pressure<<'\t'<<p.transitions
            <<'\t'<<p.longest_blocked<<'\t'<<p.extra<<'\t'<<p.earned<<'\t'<<p.spent
            <<'\t'<<c.hits<<'\t'<<c.misses<<'\t'<<c.evictions<<'\t'<<c.activation_calls
            <<'\t'<<c.witness_bound_checks<<'\t'<<c.witness_entries_read<<'\t'<<full
            <<'\t'<<c.streaming_checks<<'\t'<<c.streaming_posting_entries<<'\t'<<c.posting_entries
            <<'\t'<<c.intersection_units<<'\t'<<stats.qualify_predicates<<'\t'<<stats.qualify_prefix_reads
            <<'\t'<<stats.qualify_full_checks<<'\t'<<d.queued<<'\t'<<d.late_check<<'\t'<<c.peak_bytes<<'\n';
        if (arm.schedule!=D::Fixed || arm.gate!=A::Original) {
            D::check(result.is_core==reference.is_core && result.core_cluster==reference.core_cluster &&
                     result.roles==reference.roles,"core assignment or role changed");
            for (std::size_t i=0;i<result.noncore_clusters.size();++i) {
                const auto& x=result.noncore_clusters[i];
                const auto& y=reference.noncore_clusters[i];
                D::check(std::is_permutation(x.begin(),x.end(),y.begin(),y.end()),"membership changed");
            }
            continue;
        }
        write_pscan_on_fli_results(dir,epsilon,5,result);
        std::cout<<"algorithm=a12_pressure\ncache_budget_bytes="<<bytes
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
                 <<'\n';
        reference=std::move(result);
    }
    runs.close();
    gates.close();
    std::cout<<"all_passed=1\n";
}
} // namespace
} // namespace hinscan

int main(int argc,char** argv) {
    using namespace hinscan;
    try {
        const bool small=argc==7 && std::string(argv[6])=="--tiny-cache";
        if ((argc!=6 && !small) || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a12 base.bri path epsilon 5 output [--tiny-cache]");
        const auto graph=HinGraph::load_binary(argv[1]);
        const auto path=parse_meta_path(graph,argv[2]);
        if (path.size()<3 || path.size()%2==0 || !std::equal(path.begin(),path.end(),path.rbegin()))
            throw std::invalid_argument("symmetric path required");
        for (std::size_t p=1;p<path.size();++p)
            if (path[p]==path[p-1]) throw std::invalid_argument("inverse cross-type relations required");
        const auto eps=SimilarityThreshold::parse(argv[3]);
        const auto index=FactorIndex::build(graph,path);
        if (index.vertex_count()<5) throw std::invalid_argument("at least five targets required");
        report(index,eps,argv[3],argv[5],small?4096:(32ULL<<20));
        return 0;
    } catch (const std::exception& ex) {
        std::cerr<<ex.what()<<'\n';
        return 1;
    }
}
