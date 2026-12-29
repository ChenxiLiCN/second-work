// A11 independent runs with a post-query join of unordered backend keys.
#include "hin/HinGraph.h"
#include "scan/DeferredAudit.h"
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace hinscan {
namespace {
using Audit=DeferredAudit;
using U=Audit::U;
using Requests=std::vector<Audit::Request>;
constexpr const char* names[]={"fixed","noncore","all","lazy","pending"};
constexpr const char* stages[]={"qualify","connect","border","absent"};
struct Flow {
    U pairs=0,positive=0,old_prefix=0,old_stream=0,new_prefix=0,new_stream=0;
};

void compare(const Requests& base,const Requests& run,const char* mode,std::ostream& out) {
    Flow cells[4][4]{};
    std::size_t i=0,j=0;
    while (i<base.size() || j<run.size()) {
        const auto* x=i<base.size()?&base[i]:nullptr;
        const auto* y=j<run.size()?&run[j]:nullptr;
        if (x && y) {
            if (x->key<y->key) y=nullptr;
            else if (y->key<x->key) x=nullptr;
            else Audit::check(x->yes==y->yes,"inconsistent backend verdict");
        }
        auto& f=cells[x?static_cast<unsigned>(x->phase):3][y?static_cast<unsigned>(y->phase):3];
        ++f.pairs;
        f.positive+=x?x->yes:y->yes;
        if (x) {++i;f.old_prefix+=x->prefix;f.old_stream+=x->stream;}
        if (y) {++j;f.new_prefix+=y->prefix;f.new_stream+=y->stream;}
    }
    for (unsigned a=0;a<4;++a) for (unsigned b=0;b<4;++b) {
        if (a==3 && b==3) continue;
        const auto& f=cells[a][b];
        out<<mode<<'\t'<<stages[a]<<'\t'<<stages[b]<<'\t'<<f.pairs<<'\t'<<f.positive
           <<'\t'<<f.old_prefix<<'\t'<<f.old_stream<<'\t'<<f.new_prefix<<'\t'<<f.new_stream<<'\n';
    }
}

void report(const FactorIndex& index,const SimilarityThreshold& eps,const std::string& epsilon,
            const std::filesystem::path& dir,bool zero) {
    std::filesystem::create_directories(dir);
    std::ofstream flow(dir/"flow.tsv"),runs(dir/"runs.tsv");
    flow.exceptions(std::ios::failbit|std::ios::badbit);
    runs.exceptions(std::ios::failbit|std::ios::badbit);
    flow<<"mode\told_stage\tnew_stage\tpairs\tpositive\told_prefix\told_stream\tnew_prefix\tnew_stream\n";
    runs<<"mode\tqueued\treleased\tdiscard_nn\tretained\ttransferred\tlate_nn\tsame_label"
        <<"\tlate_check\tlate_yes\tlate_backend\tleft_rows\tpeak_slots\texception_bytes\tledger_bytes"
        <<"\tqualify_candidates\tqualify_checks\tincoming\tmask_tests\tmask_rejects\trequests"
        <<"\tprefix_calls\tprefix_reads\tfull\tstreams\tstream_entries\tq_activations\tq_generated"
        <<"\tconnect_checks\tborder_checks\tall_requests\tall_prefix\tall_stream\tall_generated"
        <<"\tall_activations\tall_evictions\tall_full\tall_intersection_units\tall_posting_entries\n";
    Requests base;
    PscanOnFliResult reference;
    for (auto mode:{Audit::Fixed,Audit::Noncore,Audit::All,Audit::Lazy,Audit::Pending}) {
        const char* label=names[mode];
        std::cerr<<"[A11] "<<label<<'\n';
        Audit d(mode,index.vertex_count(),base.size()+base.size()/10);
        OrderedStats stats;
        auto result=run_ordered_scan(index,eps,5,zero?0:(32ULL<<20),stats,{},
                     OrderedBounds::Duplicate,MaskMode::Fixed1024,Ablation::NoEndpoint);
        d.verify(stats,result.stats);
        const auto& c=result.stats.adaptive_cache;
        runs<<label<<'\t'<<d.queued<<'\t'<<d.released<<'\t'<<d.discard_nn<<'\t'<<d.retained
            <<'\t'<<d.transferred<<'\t'<<d.late_nn<<'\t'<<d.same_label<<'\t'<<d.late_check
            <<'\t'<<d.late_yes<<'\t'<<d.late_backend<<'\t'<<d.left_rows<<'\t'<<d.peak_slots
            <<'\t'<<d.exceptions.size()*sizeof(std::array<VertexId,3>)
            <<'\t'<<d.ledger.capacity()*sizeof(Audit::Request)
            <<'\t'<<stats.qualify_candidates<<'\t'<<stats.qualify_checks<<'\t'<<stats.incoming
            <<'\t'<<stats.mask.tests<<'\t'<<stats.mask.rejects<<'\t'<<stats.qualify_predicates
            <<'\t'<<stats.qualify_prefix_checks<<'\t'<<stats.qualify_prefix_reads<<'\t'<<stats.qualify_full_checks
            <<'\t'<<d.qualify_streams<<'\t'<<d.qualify_stream_entries<<'\t'<<d.qualify_activations
            <<'\t'<<d.qualify_generated<<'\t'<<stats.connect_checks<<'\t'<<stats.border_checks
            <<'\t'<<result.stats.exact_similarity_checks<<'\t'<<c.witness_entries_read
            <<'\t'<<c.streaming_posting_entries<<'\t'<<c.posting_entries<<'\t'<<c.activation_calls
            <<'\t'<<c.evictions<<'\t'<<c.list_checks+c.bitmap_checks+c.streaming_checks
            <<'\t'<<c.intersection_units<<'\t'<<result.stats.degree_bucket_posting_entries_read<<'\n';
        if (mode!=Audit::Fixed) {
            Audit::check(result.is_core==reference.is_core && result.core_cluster==reference.core_cluster &&
                         result.roles==reference.roles,"core assignment or role changed");
            for (std::size_t i=0;i<result.noncore_clusters.size();++i) {
                const auto& a=result.noncore_clusters[i];
                const auto& b=reference.noncore_clusters[i];
                Audit::check(std::is_permutation(a.begin(),a.end(),b.begin(),b.end()),"membership changed");
            }
            compare(base,d.ledger,label,flow);
            continue;
        }
        base=std::move(d.ledger);
        compare(base,base,label,flow);
        write_pscan_on_fli_results(dir,epsilon,5,result);
        std::cout<<"algorithm=a11_deferred\ncache_budget_mib="<<(zero?0:32)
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
                 <<"\ntrace_bytes="<<sizeof(Audit::Request)*base.capacity()<<'\n';
        reference=std::move(result);
    }
    runs.close();
    flow.close();
    std::cout<<"all_passed=1\n";
}
} // namespace
} // namespace hinscan

int main(int argc,char** argv) {
    using namespace hinscan;
    try {
        const bool zero=argc==7 && std::string(argv[6])=="--zero-cache";
        if ((argc!=6 && !zero) || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a11 base.bri path epsilon 5 output [--zero-cache]");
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
