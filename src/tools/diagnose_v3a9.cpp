#include "hin/HinGraph.h"
#include "scan/OrderedScan.h"
#include "scan/OverlapAudit.h"
#include <algorithm>
#include <iostream>
#include <stdexcept>

int main(int argc,char** argv) {
    using namespace hinscan;
    try {
        const bool zero=argc==7 && std::string(argv[6])=="--zero-cache";
        if ((argc!=6 && !zero) || std::string(argv[4])!="5")
            throw std::invalid_argument("usage: diagnose_v3a9 base.bri path epsilon 5 output [--zero-cache]");
        const auto graph=HinGraph::load_binary(argv[1]);
        const auto path=parse_meta_path(graph,argv[2]);
        if (path.size()<3 || path.size()%2==0 || !std::equal(path.begin(),path.end(),path.rbegin()))
            throw std::invalid_argument("symmetric path required");
        for (std::size_t p=1;p<path.size();++p)
            if (path[p]==path[p-1]) throw std::invalid_argument("inverse cross-type relations required");
        const auto eps=SimilarityThreshold::parse(argv[3]);
        const auto index=FactorIndex::build(graph,path);
        if (index.vertex_count()<5) throw std::invalid_argument("at least five targets required");
        auto& audit=OverlapAudit::get(index);
        OrderedStats stats;
        const auto result=run_ordered_scan(index,eps,5,zero?0:(32ULL<<20),stats,{},
                 OrderedBounds::Duplicate,MaskMode::Fixed1024,Ablation::NoEndpoint);
        write_pscan_on_fli_results(argv[5],argv[3],5,result);
        audit.report(argv[5]);
        const auto& c=result.stats.adaptive_cache;
        std::cout<<"algorithm=a9_opportunity\ncache_budget_mib="<<(zero?0:32)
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
                 <<"\ntarget_vertices="<<index.vertex_count()<<"\nall_passed=1\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr<<"diagnose_v3a9: "<<ex.what()<<'\n';
        return 1;
    }
}
