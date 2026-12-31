#include "index/A13Layout.h"

namespace {
using namespace hinscan::a13;

template<bool Packed> void run(const Layout& l,const fs::path& dir,U budget,unsigned repeats) {
    Work global;
    auto start=Clock::now();
    full_pass<Packed>(l,global);
    const double degree_ms=ms(start);
    std::array<U,7> sizes{},vertices{},tables{},packed{},items{},bytes{};
    for (Id a:l.c.size) {
        ++sizes[band(a)];
        vertices[band(a)]+=a;
    }
    for (Id w=0;w<l.format.size();++w) {
        const auto n=l.c.posting[w].size();
        const auto b=band(n);
        ++tables[b];
        packed[b]+=l.format[w];
        items[b]+=n;
        bytes[b]+=U(l.lengths[w])*(l.format[w]?12:4);
    }
    std::ofstream dist(dir/"distribution.tsv");
    dist.exceptions(std::ios::failbit|std::ios::badbit);
    dist<<"band\tclasses\tvertices\ttables\tpacked_tables\tclass_incidences\tpayload_bytes\trows\n";
    const char* bins[]={"0","1","2-4","5-16","17-64","65-256","257+"};
    for (unsigned k=0;k<7;++k)
        dist<<bins[k]<<'\t'<<sizes[k]<<'\t'<<vertices[k]<<'\t'<<tables[k]<<'\t'<<packed[k]
            <<'\t'<<items[k]<<'\t'<<bytes[k]<<'\t'<<global.rows[k]<<'\n';
    dist.close();
    std::cout<<"degree_ms="<<degree_ms<<"\nclass_edges="<<global.edges2/2
             <<"\nrow_items="<<global.cells<<"\nrow_members="<<global.neighbors
             <<"\ndegree_input_bytes="<<global.bytes()<<'\n';
    U total=(l.c.rep.size()+WIDTH-1)/WIDTH;
    U count=budget ? std::min(total,budget) : total;
    std::cout<<"total_blocks="<<total<<"\nsampled_blocks="<<count<<'\n';
    std::ofstream file(dir/"rounds.tsv");
    file.exceptions(std::ios::failbit|std::ios::badbit);
    file<<"round\tpairs\tcontainment\tcommon_sum\tright_builds\traw_reads\tchunk_reads"
        <<"\tinput_bytes\tprobes\tleft_ms\tright_ms\tintersection_ms\tbatch_ms\n";
    Batch<Packed> batch(l);
    Work ref;
    for (unsigned rep=0;rep<=repeats;++rep) {
        Work cost;
        std::unique_ptr<Oracle> oracle;
        if (!rep) oracle=std::make_unique<Oracle>(l.c);
        start=Clock::now();
        for (U k=0;k<count;++k) {
            const auto b=(2*k+1)*total/(2*count);
            batch.run(Id(b*WIDTH),cost,oracle.get());
        }
        const auto batch_ms=ms(start);
        if (!rep) {
            if (count==total) check(cost.pairs==global.edges2/2,"incomplete exhaustive pass");
            ref=cost;
            continue;
        }
        check(cost.pairs==ref.pairs && cost.sum_common==ref.sum_common && cost.probes==ref.probes &&
              cost.rights==ref.rights && cost.ids==ref.ids && cost.chunks==ref.chunks,
              "changed sample between repeats");
        file<<rep<<'\t'<<cost.pairs<<'\t'<<cost.containment<<'\t'<<cost.sum_common<<'\t'<<cost.rights
            <<'\t'<<cost.ids<<'\t'<<cost.chunks<<'\t'<<cost.bytes()<<'\t'<<cost.probes
            <<'\t'<<cost.left_ms<<'\t'<<cost.right_ms<<'\t'<<cost.score_ms<<'\t'<<batch_ms<<'\n';
    }
    file.close();
}

U number(const std::string& s) {
    check(!s.empty() && s.find_first_not_of("0123456789")==std::string::npos,"nonnegative integer needed");
    return std::stoull(s);
}
} // namespace

int main(int argc,char** argv) {
    try {
        check(argc==7,"usage: diagnose_v3a13 base.bri path raw|id|owner|hybrid blocks repeats output");
        const std::string label=argv[3];
        check(label=="raw" || label=="id" || label=="owner" || label=="hybrid","unknown mode");
        const auto mode=label=="raw"?Mode::Raw:label=="id"?Mode::IdOrder:
                        label=="owner"?Mode::Owner:Mode::Hybrid;
        auto blocks=number(argv[4]),repeats=number(argv[5]);
        check(repeats>=1 && repeats<=100,"repeats must be 1..100");
        const fs::path dir=argv[6];
        fs::create_directories(dir);
        const auto file=dir/"factors.bin";
        check(fs::is_empty(dir),"fresh output directory required");
        auto start=Clock::now();
        auto graph=hinscan::HinGraph::load_binary(argv[1]);
        const auto load=ms(start);
        const auto path=hinscan::parse_meta_path(graph,argv[2]);
        check(path.size()>=3 && path.size()%2==1 &&
              std::equal(path.begin(),path.end(),path.rbegin()),"symmetric path required");
        for (std::size_t i=1;i<path.size();++i)
            check(path[i]!=path[i-1],"cross-type inverse relations required");
        start=Clock::now();
        auto f=hinscan::FactorIndex::build(graph,path);
        const auto fli=ms(start);
        start=Clock::now();
        const Classes classes(f);
        const auto group=ms(start);
        const Layout l(classes,mode);
        l.verify();
        start=Clock::now();
        const auto bytes=l.serialize(file);
        const auto write=ms(start);
        const auto sidecar=mode==Mode::Raw?0:l.serialize(dir/"coordinates.bin",true);
        const auto rebuild=l.verify_compact(file);
        std::cout<<"mode="<<label<<"\nvertices="<<f.vertex_count()<<"\ncenters="<<f.center_count()
                 <<"\nincidences="<<f.stats().half_path_incidences<<"\nprojected_edges="<<f.stats().exact_projected_edges
                 <<"\nclasses="<<classes.rep.size()<<"\nclass_incidences="<<classes.incidence
                 <<"\npair_deliveries="<<classes.upper<<"\nnonempty="<<l.nonempty
                 <<"\ntiles="<<l.mass.size()<<"\nraw_tables="<<l.raw_tables<<"\npacked_tables="<<l.packed_tables
                 <<"\nraw_items="<<l.raw.size()<<"\nchunks="<<l.words.size()
                 <<"\npayload_bytes="<<l.payload()<<"\nview_bytes="<<bytes+sidecar
                 <<"\ncompact_bytes="<<bytes<<"\ncoordinate_bytes="<<sidecar<<"\nrebuild_ms="<<rebuild
                 <<"\nload_ms="<<load<<"\nfli_ms="<<fli<<"\nclass_ms="<<group
                 <<"\ncoordinate_ms="<<l.coordinate_ms<<"\nencode_ms="<<l.encode_ms
                 <<"\nwrite_ms="<<write<<"\nroundtrip="<<f.stats().used_roundtrip_metadata<<'\n';
        if (mode==Mode::Raw) run<false>(l,dir,blocks,unsigned(repeats));
        else run<true>(l,dir,blocks,unsigned(repeats));
        std::cout<<"all_passed=1\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr<<ex.what()<<'\n';
        return 1;
    }
}
