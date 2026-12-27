#include "hin/HinGraph.h"
#include "index/FactorIndex.h"
#include "scan/PscanOnFli.h"
#include "scan/OrderedScan.h"
#include "scan/RegionCompletion.h"
#include <algorithm>
#include <fstream>
#include <iostream>
#include <limits>
#include <numeric>
#include <random>
#include <set>
#include <stdexcept>

using namespace hinscan;
namespace {
std::uint64_t component_runs=0;
std::uint64_t slim_runs=0;
void require(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}
std::uint64_t common(const std::vector<VertexId>& a, const std::vector<VertexId>& b) {
    std::uint64_t result = 0;
    for (const auto v : a) result += std::binary_search(b.begin(), b.end(), v);
    return result;
}
// Independent oracle: traverse the WHOLE path using sets, not FLI witnesses,
// projected-degree stamps, lazy union, or adaptive cache implementations.
std::vector<std::vector<VertexId>> oracle_neighborhoods(
    const HinGraph& graph, const std::vector<std::uint32_t>& path) {
    std::vector<std::vector<VertexId>> result(graph.vertex_types()[path.front()].count);
    for (VertexId v=0; v<result.size(); ++v) {
        std::set<VertexId> frontier{v};
        for (std::size_t step=1; step<path.size(); ++step) {
            std::set<VertexId> next;
            const auto transition = graph.transition(path[step-1], path[step]);
            for (const auto x : frontier) {
                const auto& adjacent = transition.neighbors(x);
                next.insert(adjacent.begin(), adjacent.end());
            }
            frontier.swap(next);
        }
        frontier.insert(v); // Structural similarity uses closed neighborhoods.
        result[v].assign(frontier.begin(), frontier.end());
    }
    return result;
}
PscanOnFliResult oracle_clustering(const std::vector<std::vector<VertexId>>& closed,
                                  const SimilarityThreshold& eps, std::uint64_t mu) {
    const auto n = closed.size();
    std::vector<std::vector<VertexId>> similar(n);
    for (VertexId u=0; u<n; ++u) for (const auto v : closed[u]) {
        if (u==v) continue;
        const auto c = common(closed[u], closed[v]);
        // Small fixtures permit an exact integer comparison without overflow.
        if (c*c*eps.denominator*eps.denominator >=
            eps.numerator*eps.numerator*closed[u].size()*closed[v].size())
            similar[u].push_back(v);
    }
    PscanOnFliResult r;
    r.is_core.resize(n);
    r.core_cluster.assign(n, std::numeric_limits<VertexId>::max());
    r.noncore_clusters.resize(n);
    r.roles.assign(n, PscanVertexRole::Outlier);
    for (VertexId v=0; v<n; ++v) r.is_core[v] = similar[v].size() + 1 >= mu;
    for (VertexId root=0; root<n; ++root) {
        if (!r.is_core[root] || r.core_cluster[root] != std::numeric_limits<VertexId>::max()) continue;
        std::vector<VertexId> queue{root};
        r.core_cluster[root] = root;
        for (std::size_t i=0; i<queue.size(); ++i) for (const auto v : similar[queue[i]]) {
            if (r.is_core[v] && r.core_cluster[v] == std::numeric_limits<VertexId>::max()) {
                r.core_cluster[v] = root;
                queue.push_back(v);
            }
        }
    }
    for (VertexId v=0; v<n; ++v) {
        if (r.is_core[v]) { r.roles[v] = PscanVertexRole::Core; continue; }
        std::set<VertexId> memberships;
        for (const auto u : similar[v]) if (r.is_core[u]) memberships.insert(r.core_cluster[u]);
        r.noncore_clusters[v].assign(memberships.begin(), memberships.end());
        if (!memberships.empty()) r.roles[v] = PscanVertexRole::Border;
    }
    for (VertexId v=0; v<n; ++v) if (!r.is_core[v] && r.noncore_clusters[v].empty()) {
        std::set<VertexId> memberships;
        for (auto u:closed[v]) {
            if (r.is_core[u]) memberships.insert(r.core_cluster[u]);
            else memberships.insert(r.noncore_clusters[u].begin(),r.noncore_clusters[u].end());
        }
        if (memberships.size()>=2) r.roles[v] = PscanVertexRole::Hub;
    }
    return r;
}
void compare(const PscanOnFliResult& a, const PscanOnFliResult& b) {
    require(a.is_core == b.is_core, "core mismatch");
    require(a.core_cluster == b.core_cluster, "component mismatch");
    require(a.noncore_clusters == b.noncore_clusters, "membership mismatch");
    require(a.roles == b.roles, "role mismatch");
}

OrderedStats verify_ordered(const FactorIndex& factor, const SimilarityThreshold& eps,
                            std::uint64_t mu, std::uint64_t budget,
                            const std::vector<std::vector<VertexId>>& rows,
                            const PscanOnFliResult& expected) {
    // Dense pair history exists only in the small-graph verifier.
    const auto n = rows.size();
    std::vector<unsigned char> history(n*n);
    struct Decision {
        VertexId left, right;
        OrderedPhase phase;
        bool similar;
    };
    std::vector<Decision> sequence;
    std::uint64_t calls = 0, repeated = 0;
    auto trace = [&](VertexId i, VertexId j, OrderedPhase phase, bool similar) {
        require(i != j && std::binary_search(rows[i].begin(), rows[i].end(), j),
                "V2 predicate on non-neighbor");
        const auto c = common(rows[i], rows[j]);
        require(similar == (c*c*eps.denominator*eps.denominator >=
                eps.numerator*eps.numerator*rows[i].size()*rows[j].size()),
                "V2 predicate differs from exact closed intersection");
        auto& mask = history[std::min(i,j)*n+std::max(i,j)];
        if (mask != 0) {
            require(mu > 5 && mask == 1 && phase != OrderedPhase::Qualification,
                    "V2 unexpected repeated pair");
            ++repeated;
        }
        mask |= phase == OrderedPhase::Qualification ? 1 : 2;
        sequence.push_back({i,j,phase,similar});
        ++calls;
    };
    OrderedStats stats;
    const auto result = run_ordered_scan(factor, eps, mu, budget, stats, trace);
    compare(result, expected);
    require(stats.qualify_checks + stats.connect_checks + stats.border_checks == calls,
            "V2 decision accounting");
    require(stats.qualify_candidates == stats.qualify_checks + stats.incoming &&
            stats.connect_candidates + stats.border_candidates ==
                stats.connect_checks + stats.border_checks + stats.covered + stats.same_component,
            "V2 candidate accounting");
    require(stats.rechecks == repeated && repeated <= stats.spill_owned_pairs,
            "V2 replay accounting");
    require(stats.peak_saved <= n*std::min<std::uint64_t>(4,mu-1) &&
            result.stats.sparse_certificate_table_bytes == 0, "V2 record storage");
    require(mu > 5 || (!stats.spilled_rows && !repeated), "V2 overflow under four slots");
    std::uint64_t d_checks=0, d_qualify=0;
    OrderedStats fixed;
    ExactNeighborhoodCacheStats fixed_cache;
    std::vector<std::size_t> fixed_requests;
    for (const auto config : {
            std::make_pair(OrderedBounds::LargestPosting,MaskMode::Off),
            std::make_pair(OrderedBounds::Disjoint,MaskMode::Off),
            std::make_pair(OrderedBounds::Shared,MaskMode::Off),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Off),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Fixed64),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Fixed256),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Fixed1024),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Adaptive),
            std::make_pair(OrderedBounds::Duplicate,MaskMode::Partition),
            std::make_pair(OrderedBounds::EarlyCut,MaskMode::Fixed1024)}) {
        const auto [mode,mask] = config;
        std::size_t cursor = 0;
        OrderedStats variant;
        std::vector<std::size_t> requests;
        auto replay = [&](VertexId i, VertexId j, OrderedPhase phase, bool similar) {
            require(cursor < sequence.size(), "V3-A extra decision");
            const auto& expected_pair = sequence[cursor++];
            if (phase==OrderedPhase::Qualification && variant.qualify_predicates>requests.size())
                requests.push_back(cursor);
            require(expected_pair.left == i && expected_pair.right == j &&
                    expected_pair.phase == phase && expected_pair.similar == similar,
                    "V3-A decision or order differs from V2");
        };
        const auto got = run_ordered_scan(factor,eps,mu,budget,variant,replay,mode,mask);
        compare(got,expected);
        require(cursor == sequence.size(), "V3-A missing decision");
        require(variant.rechecks == stats.rechecks && variant.spilled_rows == stats.spilled_rows &&
                variant.peak_saved == stats.peak_saved, "V3-A changed ordered records");
        require(variant.posting_accepts + variant.disjoint_accepts + variant.disjoint_rejects +
                variant.endpoint_accepts + variant.containment_accepts + variant.initial_accepts +
                variant.mask.rejects + got.stats.exact_similarity_checks == result.stats.exact_similarity_checks,
                "V3-A incorrect number of bypassed predicates");
        if (mode==OrderedBounds::Duplicate && mask==MaskMode::Off) {
            d_checks = got.stats.exact_similarity_checks;
            d_qualify = variant.qualify_predicates;
        }
        const auto& m = variant.mask;
        if (mask!=MaskMode::Off && mu<=5 && n>=mu) {
            require(m.tests + m.skipped == d_checks &&
                    m.rejects + got.stats.exact_similarity_checks == d_checks &&
                    m.qualify_rejects + variant.qualify_predicates == d_qualify,
                    "A6 decision accounting");
            require(m.rows0 + m.rows64 + m.rows256 + m.rows1024 == n &&
                    m.data_bytes >= 8*m.rows64+32*m.rows256+128*m.rows1024,
                    "A6 row storage");
        } else {
            require(!m.tests && !m.rejects && !m.data_bytes && !m.meta_bytes,
                    "mask enabled in baseline or fallback");
        }
        if (mode == OrderedBounds::LargestPosting) {
            require(!variant.disjoint_accepts && !variant.disjoint_rejects &&
                    !variant.summary_bytes, "A1 used A2 summary");
        }
        const auto& c = got.stats.adaptive_cache;
        if (mode==OrderedBounds::Duplicate && mask==MaskMode::Fixed1024) {
            fixed=variant;
            fixed_cache=c;
            fixed_requests=requests;
        }
        if (mode==OrderedBounds::EarlyCut) {
            require(requests==fixed_requests && variant.mask.rejects==fixed.mask.rejects &&
                    variant.cut_skipped==fixed.cut_skipped && variant.covered==fixed.covered &&
                    variant.qualify_checks==fixed.qualify_checks && variant.saved==fixed.saved &&
                    c.witness_entries_read==fixed_cache.witness_entries_read &&
                    c.activation_calls==fixed_cache.activation_calls && c.misses==fixed_cache.misses &&
                    c.hits==fixed_cache.hits && c.streaming_checks==fixed_cache.streaming_checks &&
                    c.list_checks==fixed_cache.list_checks && c.bitmap_checks==fixed_cache.bitmap_checks,
                    "A7 early cut changed cache path or decision sequence");
            if (mu<=5) {
                require(variant.incoming==0 && variant.qualify_candidates+fixed.incoming==fixed.qualify_candidates &&
                        variant.early_skips>=fixed.incoming,"invalid pre-heap filtering");
            } else require(!variant.early_skips,"unexpected A7 spill handling");
        }
        if (mode != OrderedBounds::Duplicate && mode!=OrderedBounds::EarlyCut)
            require(!variant.initial_accepts && !c.budget_accepts && !c.budget_rejects &&
                    !c.budget_updates, "unexpected duplicate budget");
        if (mode == OrderedBounds::LargestPosting || mode == OrderedBounds::Disjoint)
            require(!c.shared_entries_saved && !variant.endpoint_accepts &&
                    !variant.containment_accepts, "A4 used in control");
        require(c.budget_accepts <= c.witness_bound_accepts &&
                c.budget_rejects <= c.witness_bound_rejects &&
                c.budget_accepts + c.budget_rejects <= c.budget_updates,
                "A4 prefix accounting");
    }
    if (mu==5 && n>=mu) {
        OrderedStats slim;
        std::size_t slim_pos=0;
        auto slim_trace = [&](VertexId i,VertexId j,OrderedPhase phase,bool yes) {
            require(slim_pos<sequence.size(),"extra slim pair");
            const auto& d=sequence[slim_pos++];
            require(d.left==i && d.right==j && d.phase==phase && d.similar==yes,
                    "slim changed decision order or outcome");
        };
        const auto chosen=run_ordered_scan(factor,eps,mu,budget,slim,slim_trace,
                                            OrderedBounds::Slim,MaskMode::Fixed1024);
        compare(chosen,expected);
        require(slim_pos==sequence.size() && !slim.endpoint_accepts &&
                slim.pilot.queries<=slim.pilot.sources &&
                slim.pilot.work<=slim.pilot.limit && slim.pilot.sources<=128,
                "slim selector accounting");
        ++slim_runs;
        for (const auto& entry : ordered_ablations) {
            const auto arm=entry.second;
            const bool schedule=arm==Ablation::NoSeed || arm==Ablation::NoStar || arm==Ablation::NoReuse;
            std::size_t pos=0;
            auto audit = [&](VertexId i,VertexId j,OrderedPhase phase,bool yes) {
                if (schedule) {
                    const auto hits=common(rows[i],rows[j]);
                    require(i!=j && std::binary_search(rows[i].begin(),rows[i].end(),j) &&
                            eps.certifies_common(hits,rows[i].size(),rows[j].size())==yes,
                            "incorrect point decision in scheduler ablation");
                } else {
                    require(pos<sequence.size(),"extra ablation pair");
                    const auto& d=sequence[pos++];
                    require(d.left==i && d.right==j && d.phase==phase && d.similar==yes,
                            "component changed ordered trace");
                }
            };
            OrderedStats ab;
            const auto alt=run_ordered_scan(factor,eps,mu,budget,ab,audit,
                                            OrderedBounds::Duplicate,MaskMode::Fixed1024,arm);
            compare(alt,expected);
            if (arm==(slim.pilot.enabled ? Ablation::NoEndpoint : Ablation::NoOwner)) {
                const auto& c=chosen.stats.adaptive_cache;
                const auto& ref=alt.stats.adaptive_cache;
                require(slim.summary_bytes==ab.summary_bytes && slim.mask.tests==ab.mask.tests &&
                        slim.mask.rejects==ab.mask.rejects && slim.qualify_predicates==ab.qualify_predicates &&
                        slim.disjoint_accepts==ab.disjoint_accepts && slim.disjoint_rejects==ab.disjoint_rejects &&
                        chosen.stats.exact_similarity_checks==alt.stats.exact_similarity_checks &&
                        c.witness_entries_read==ref.witness_entries_read && c.hits==ref.hits &&
                        c.misses==ref.misses && c.streaming_checks==ref.streaming_checks &&
                        c.list_checks==ref.list_checks && c.bitmap_checks==ref.bitmap_checks,
                        "pilot polluted selected execution path");
            }
            require(schedule || pos==sequence.size(),"missing ablation pair");
            if (arm==Ablation::NoEndpoint || arm==Ablation::Lean)
                require(!ab.endpoint_accepts && ab.summary_bytes+sizeof(VertexId)*n==fixed.summary_bytes,
                        "retained endpoint array");
            if (arm==Ablation::NoReuse)
                require(!ab.saved && !ab.covered && !ab.positive_bytes,"qualification reuse still enabled");
            if (arm==Ablation::NoBudget || arm==Ablation::NoBudgetShared)
                require(!ab.initial_accepts && !alt.stats.adaptive_cache.budget_updates &&
                        ab.mask.rejects==fixed.mask.rejects,"budget switch changed mask rejection");
            if (arm==Ablation::NoBudgetShared)
                require(!alt.stats.adaptive_cache.shared_entries_saved,"shared shortcut still enabled");
            if (arm==Ablation::NoSeed)
                require(!alt.stats.block_core_vertices,"seed shortcut still enabled");
            if (arm==Ablation::NoStar)
                require(!alt.stats.block_prefix_entries_skipped,"star shortcut still enabled");
            ++component_runs;
        }
    }
    return stats;
}

struct MaskAudit {
    std::uint64_t pairs=0, mixed=0, skipped=0, tighter=0, repeats=0;
};

void verify_mask_bounds(const FactorIndex& factor, const std::vector<std::vector<VertexId>>& rows,
                        const SimilarityThreshold& eps, MaskAudit& audit) {
    std::vector<VertexId> order(rows.size());
    std::iota(order.begin(),order.end(),0);
    std::sort(order.begin(),order.end(),[&](auto i,auto j){return rows[i].size()<rows[j].size();});
    const MaskMode modes[] = {MaskMode::Fixed64,MaskMode::Fixed256,MaskMode::Fixed1024,
                              MaskMode::Adaptive,MaskMode::Partition};
    NeighborhoodMask masks[5];
    MaskStats stats[5];
    for (unsigned k=0; k<5; ++k) masks[k].build(factor,eps,order,modes[k],stats[k]);
    for (VertexId u=0; u<rows.size(); ++u) {
        for (auto v : rows[u]) {
            if (v<=u) continue;
            const auto exact=common(rows[u],rows[v]);
            const auto copies=common(factor.witnesses(u),factor.witnesses(v));
            const auto a=rows[u].size(), b=rows[v].size();
            require(copies>0,"adjacent pair has no shared witness");
            std::uint64_t upper[5]{};
            for (unsigned k=0; k<5; ++k) {
                upper[k]=masks[k].upper(u,v,a,b,copies,stats[k]);
                require(exact<=upper[k] && upper[k]<=std::min(a,b),"invalid mask upper");
            }
            require(upper[2]<=upper[1] && upper[1]<=upper[0],"nested widths not monotone");
            const auto reversed=masks[4].upper(v,u,b,a,copies,stats[4]);
            const auto single=masks[4].upper(v,u,b,a,1,stats[4]);
            require(upper[4]==reversed && reversed<=single && single<=upper[3],
                    "partition, orientation or shared correction is unsafe");
            ++audit.pairs;
            audit.tighter += upper[4]<upper[3];
            audit.repeats += copies>1;
        }
    }
    audit.mixed += stats[3].mixed;
    audit.skipped += stats[3].skipped;
}

void verify_mask_widths(const std::filesystem::path& dir, MaskAudit& audit) {
    std::filesystem::create_directories(dir/"edge");
    std::vector<std::pair<unsigned,unsigned>> edges;
    unsigned next=10,w=1;
    const unsigned degrees[]={360,390,430,460,720,800,1600,1700,2000,2200};
    for (unsigned i=0; i<10; ++i) {
        edges.emplace_back(i,0);
        for (unsigned left=degrees[i]-10; left;) {
            const auto size=std::min(15U,left);
            edges.emplace_back(i,w);
            for (unsigned j=0; j<size+2; ++j) {
                if (j<size) edges.emplace_back(next+j,w);
                edges.emplace_back(next+j,w+1);
            }
            next+=size+2;
            w+=2;
            left-=size;
        }
    }
    {
        std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
        schema << "2\nA " << next << "\nB " << w << "\n1\n0 1 " << edges.size() << '\n';
        relation << "0 1 " << edges.size() << '\n';
        for (const auto& e : edges) relation << e.first << ' ' << e.second << '\n';
    }
    const auto graph=HinGraph::load(dir);
    const auto path=parse_meta_path(graph,"A-B-A");
    const auto factor=FactorIndex::build(graph,path);
    const auto expected=oracle_neighborhoods(graph,path);
    const auto eps=SimilarityThreshold::parse("0.9");
    verify_mask_bounds(factor,expected,eps,audit);
    const auto truth=oracle_clustering(expected,eps,5);
    for (auto mode : {MaskMode::Adaptive,MaskMode::Partition}) {
        OrderedStats stats;
        compare(run_ordered_scan(factor,eps,5,0,stats,{},OrderedBounds::Duplicate,mode),truth);
        require(stats.mask.mixed && stats.mask.skipped && stats.mask.rejects &&
                stats.mask.rows64 && stats.mask.rows256 && stats.mask.rows1024,
                "inactive mixed-width or missing-mask path");
    }
}

void verify_ordered_overflow(const std::filesystem::path& root) {
    for (bool border : {false,true}) {
        const auto dir = root / (border ? "border" : "core");
        std::filesystem::create_directories(dir/"edge");
        std::vector<std::pair<unsigned,unsigned>> edges;
        for (unsigned u=0; u<7; ++u)
            for (unsigned v=u+1; v<7; ++v) edges.emplace_back(u+border,v+border);
        if (border) for (auto v : {1,2,3,4,5,8}) edges.emplace_back(0,v);
        {
            std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
            schema << "2\nA " << (border ? 9 : 7) << "\nB " << edges.size()
                   << "\n1\n0 1 " << 2*edges.size() << '\n';
            relation << "0 1 " << 2*edges.size() << '\n';
            for (std::size_t w=0; w<edges.size(); ++w)
                relation << edges[w].first << ' ' << w << '\n' << edges[w].second << ' ' << w << '\n';
        }
        const auto graph = HinGraph::load(dir);
        const auto path = parse_meta_path(graph,"A-B-A");
        const auto rows = oracle_neighborhoods(graph,path);
        const auto eps = SimilarityThreshold::parse(border ? "0.7" : "1");
        const auto stats = verify_ordered(FactorIndex::build(graph,path),eps,7,0,rows,
                                          oracle_clustering(rows,eps,7));
        require(stats.spilled_rows && stats.rechecks, "V2 spill fixture never replayed");
        require(border ? stats.border_rechecks > 0 : stats.connect_rechecks > 0,
                "V2 spill replay in wrong phase");
    }
}

void verify_a4_prefix(const std::filesystem::path& root) {
    // Exercise the local rules even when the ordered scheduler would decide
    // these pairs before the prefix. Enable memoization and force prefix checks.
    using Tables = std::vector<std::vector<VertexId>>;
    auto trial = [&](const char* name, unsigned n, const Tables& tables,
                     unsigned threshold, unsigned slack, unsigned allowance,
                     bool accept, bool reject) {
        const auto dir = root/name;
        std::filesystem::create_directories(dir/"edge");
        std::size_t edges = 0;
        for (const auto& row : tables) edges += row.size();
        {
            std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
            schema << "2\nA " << n << "\nB " << tables.size() << "\n1\n0 1 " << edges << '\n';
            relation << "0 1 " << edges << '\n';
            for (std::size_t w=0; w<tables.size(); ++w)
                for (auto v : tables[w]) relation << v << ' ' << w << '\n';
        }
        const auto graph = HinGraph::load(dir);
        const auto path = parse_meta_path(graph,"A-B-A");
        const auto factor = FactorIndex::build(graph,path);
        const auto rows = oracle_neighborhoods(graph,path);
        const auto c = common(rows[0],rows[1]);
        std::vector<VertexId> tags(tables.size(),n);
        for (auto w : factor.witnesses(0)) tags[w] = 0;
        ExactNeighborhoodCache cache(factor,4096,true,false,false,true,false,false,false,false,true);
        cache.activate(0);
        const QualificationEvidence proof{tags,0,true,slack,allowance};
        require(cache.check_qualified(1,threshold,proof)==(c>=threshold), "A4 incorrect bound");
        require(cache.stats().shared_entries_saved==tables[0].size() &&
                cache.stats().budget_accepts==accept && cache.stats().budget_rejects==reject,
                "A4 missing branch coverage");
        cache.activate(1);
        require(cache.check(0,threshold)==(c>=threshold) && cache.stats().pair_bound_hits==1,
                "A4 reversed memo not reused");
        require(cache.check(0,c) && !cache.check(0,c+1), "A4 reversed bound invalid at equality");
        const auto eps = SimilarityThreshold::parse("0.6");
        verify_ordered(factor,eps,5,0,rows,oracle_clustering(rows,eps,5));
    };
    trial("reject",16,{{0,1,2,3},{1,4,5,6},{1,7,8,9},{0,10,11,12,13,14,15}},
          6,0,6,false,true);
    trial("accept",12,{{0,1,2,3},{1,4,5,6},{1,7,8,9},{0,4,5,7,8,10,11}},
          8,0,6,true,false);
    trial("equality",8,{{0,1},{1,2,3,4},{1,2,3,5},{0,4},{0,5},{0,6,7}},
          4,2,6,false,false);
    std::cout << "a4_prefix_verified=1\n";
}

void verify_witness_prefix(const std::filesystem::path& dir) {
    std::filesystem::create_directories(dir/"edge");
    {
        // Two neighborhoods overlap only at vertices 0 and 1. The first
        // posting for vertex 1 begins with one hit followed by 128 misses.
        std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
        schema << "2\nA 256\nB 3\n1\n0 1 258\n";
        relation << "0 1 258\n1 0\n0 1\n0 2\n1 2\n";
        for (unsigned v=2; v<128; ++v) relation << v << " 1\n";
        for (unsigned v=128; v<256; ++v) relation << v << " 0\n";
    }
    const auto graph = HinGraph::load(dir);
    const auto path = parse_meta_path(graph,"A-B-A");
    const auto factor = FactorIndex::build(graph,path);
    const auto expected = oracle_neighborhoods(graph,path);
    ExactNeighborhoodCache cache(factor,0,true,true,false,true,false,false,false,false,true);
    auto check = [&](VertexId left, VertexId right, std::uint64_t required) {
        require(cache.check(right,required)==(common(expected[left],expected[right])>=required),
                "witness prefix changed similarity decision");
    };
    cache.activate(0);
    check(0,1,100); // 31 misses suffice. The 32nd entry reaches that threshold.
    const auto first = cache.stats().witness_entries_read;
    require(first==32 && cache.stats().witness_prefix_stops==1,
            "expected rejection at the end of the first chunk");
    cache.activate(0);
    check(0,1,100);
    require(cache.stats().witness_entries_read==first,
            "repeated rejection read the posting again");
    check(0,1,99); // The saved prefix is one miss short of rejecting.
    require(cache.stats().witness_entries_read==64 && cache.stats().witness_prefix_resumes==1,
            "lower threshold did not resume the incomplete posting");
    check(0,1,2); // Full posting is one miss short of rejecting. The pair is similar.
    require(cache.stats().witness_entries_read==131 && cache.stats().witness_prefix_resumes==2,
            "exact fallback did not finish the suffix and process the second witness");
    cache.activate(1);
    check(1,0,100);
    require(cache.stats().witness_entries_read==163 && cache.stats().witness_prefix_stops==3,
            "switching active vertices did not reset the posting cursor");
    cache.activate(0);
    check(0,1,2);
    require(cache.stats().witness_entries_read==294,
            "returning to a previous active vertex reused stale counts");
    ExactNeighborhoodCache a4(factor,0,true,true,false,true,false,false,false,false,true);
    const std::vector<VertexId> tags{1,0,0};
    const QualificationEvidence proof{tags,0,true,0,128};
    a4.activate(0);
    require(!a4.check_qualified(1,100,proof) && !a4.check_qualified(1,99,proof) &&
            a4.stats().witness_entries_read==64 && !a4.stats().budget_updates,
            "A4 incomplete prefix entered aggregate");
    require(a4.check_qualified(1,2,proof) && a4.stats().witness_entries_read==129 &&
            a4.stats().witness_prefix_resumes==2 && a4.stats().budget_updates==1,
            "A4 resumed prefix counted twice");
}

void verify_witness_reuse(const std::filesystem::path& dir) {
    std::filesystem::create_directories(dir/"edge");
    {
        // Candidates 1 and 2 share the longest posting (witness 3).
        // Candidate 2 has an additional posting before it in witness order.
        std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
        schema << "2\nA 256\nB 4\n1\n0 1 291\n";
        relation << "0 1 291\n0 0\n1 0\n2 0\n2 1\n0 2\n1 3\n2 3\n";
        for (unsigned v=3; v<34; ++v) relation << v << " 1\n";
        for (unsigned v=3; v<128; ++v) relation << v << " 2\n";
        for (unsigned v=128; v<256; ++v) relation << v << " 3\n";
    }
    const auto graph = HinGraph::load(dir);
    const auto path = parse_meta_path(graph,"A-B-A");
    const auto factor = FactorIndex::build(graph,path);
    const auto expected = oracle_neighborhoods(graph,path);
    ExactNeighborhoodCache prefix(factor,0,true,true,false,true,false,false,false,false,true);
    ExactNeighborhoodCache reuse(factor,0,true,true,false,true,false,false,false,false,true,true);
    auto activate = [&](VertexId left) { prefix.activate(left); reuse.activate(left); };
    auto check = [&](VertexId left, VertexId right, std::uint64_t required) {
        const bool answer = common(expected[left],expected[right]) >= required;
        require(prefix.check(right,required)==answer, "prefix witness mismatch");
        require(reuse.check(right,required)==answer, "reused witness bound changed a decision");
    };
    activate(0);
    check(0,1,100); // Witness 3 now has at least 62 known misses.
    const auto before = reuse.stats().witness_entries_read;
    require(before==prefix.stats().witness_entries_read && reuse.stats().witness_reuse_rejects==0,
            "reuse used a witness before seeing its posting");
    check(0,2,101); // Degree 162 minus 62 is below the required 101.
    require(reuse.stats().witness_entries_read==before && reuse.stats().witness_reuse_rejects==1,
            "cached missing neighbors did not skip the earlier posting");
    require(prefix.stats().witness_entries_read==before+32, "fixture did not exercise the earlier posting");
    check(0,1,4); // Finishes witness 3, with exactly 128 missing.
    check(0,2,34); // Degree minus 128 equals 34; the pair really is similar.
    require(reuse.stats().witness_reuse_rejects==1, "equality must not reject");
    activate(1);
    check(1,2,120); // The old 128 misses would reject this similar pair.
    require(reuse.stats().witness_reuse_rejects==1, "reused a bound from the previous active vertex");
}

void verify_reverse_witness_counts(const std::filesystem::path& dir) {
    std::filesystem::create_directories(dir/"edge");
    {
        // Vertex 0 has three neighbors. One neighbor has a long witness
        // posting with most of its vertices outside that neighborhood.
        std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
        const unsigned edges = 993 + 3 + 30 + 1;
        schema << "2\nA 1025\nB 4\n1\n0 1 " << edges << '\n';
        relation << "0 1 " << edges << "\n1 0\n0 2\n1 2\n2 2\n1024 3\n";
        for (unsigned v=32; v<1024; ++v) relation << v << " 0\n";
        for (unsigned v=2; v<32; ++v) relation << v << " 1\n";
    }
    const auto graph = HinGraph::load(dir);
    const auto path = parse_meta_path(graph,"A-B-A");
    const auto factor = FactorIndex::build(graph,path);
    const auto expected = oracle_neighborhoods(graph,path);
    ExactNeighborhoodCache control(factor,0,true,true,false,true);
    ExactNeighborhoodCache reverse(factor,0,true,true,false,true,false,false,false,true);
    auto check = [&](VertexId left, VertexId right, std::uint64_t required) {
        const bool answer = common(expected[left],expected[right]) >= required;
        require(control.check(right,required)==answer, "control witness mismatch");
        require(reverse.check(right,required)==answer, "reverse witness mismatch");
    };
    control.activate(0);
    reverse.activate(0);
    check(0,2,4);
    require(reverse.stats().reverse_witness_units>0 &&
            reverse.stats().reverse_witness_completions==0, "expected partial reverse sweep");
    require(reverse.stats().reverse_witness_units*4<=control.stats().witness_entries_read,
            "reverse sweep exceeded its work allowance");
    control.activate(0);
    reverse.activate(0);
    check(0,1,3);
    require(reverse.stats().reverse_witness_completions==1 &&
            reverse.stats().reverse_witness_hits>0, "long posting did not trigger a completed sweep");
    require(reverse.stats().reverse_witness_units + reverse.stats().witness_entries_read
            < control.stats().witness_entries_read, "completed sweep did not avoid the long posting");
    check(0,1024,1);
    control.activate(1024);
    reverse.activate(1024);
    check(1024,1,1);
    check(1024,0,1);
    require(reverse.stats().reverse_witness_completions==2, "new active row did not restart sweep");
}
}
int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::invalid_argument("Usage: verify_adaptive_fli <fixture-output-directory>");
        verify_ordered_overflow(std::filesystem::path(argv[1])/"ordered");
        verify_a4_prefix(std::filesystem::path(argv[1])/"a4");
        MaskAudit masks;
        verify_mask_widths(std::filesystem::path(argv[1])/"a6",masks);
        std::uint64_t ordered_cases=0;
        verify_witness_prefix(std::filesystem::path(argv[1])/"witness-prefix");
        verify_witness_reuse(std::filesystem::path(argv[1])/"witness-reuse");
        verify_reverse_witness_counts(std::filesystem::path(argv[1])/"reverse-witness");
        std::uint64_t predicates=0, cluster_cases=0, evictions=0, bitmap_checks=0, list_checks=0;
        std::uint64_t streaming_checks=0, pair_bound_hits=0, equal_factor_checks=0;
        std::uint64_t witness_accepts=0, witness_rejects=0, witness_hits=0;
        std::uint64_t witness_bitmap_checks=0;
        std::uint64_t single_complete=0, single_accept=0, single_reject=0;
        std::uint64_t lean_sparse_clears=0, lean_full_writes=0, lean_cases=0;
        std::mt19937 random(20260905);
        const auto huge=std::numeric_limits<std::uint64_t>::max();
        const SimilarityThreshold unit{huge,huge};
        require(unit.certifies_common(huge,huge,huge), "wide certificate equality");
        require(!unit.certifies_common(huge-1,huge,huge), "wide certificate rejection");
        std::uint64_t new_core_cases=0, region_cases=0, resolved_cases=0, fallback_cases=0;
        for (unsigned fixture=0; fixture<18; ++fixture) {
            const unsigned n = fixture==0 ? 0 : fixture==1 ? 1 : fixture==2 ? 7 : fixture==3 ? 65 : 257;
            const unsigned m = fixture<4 ? 5 : fixture==4 ? 257 : fixture==15 ? 80 : 23;
            std::vector<std::pair<unsigned,unsigned>> edges;
            for (unsigned u=0; u<n; ++u) for (unsigned v=0; v<m; ++v) {
                bool present = false;
                if (fixture==2) present = (u<5 && v<3);
                if (fixture==3) present = true; // Dense bitmap, non-word-aligned domain.
                if (fixture==4) present = u==v; // Lists, singleton neighborhoods.
                if (fixture==5) present = u/16==v; // Sparse bitmaps.
                if (fixture>=6 && fixture<14) present = random()%1000 < (fixture-5)*17;
                if (fixture==10) present = (v==0 && u<=5) || (v==1 && (u==0 || (u>=6 && u<=10)));
                if (fixture==11) present = u<4 && v<4; // Duplicate witnesses cannot add density.
                if (fixture==12) present = v<3 && u>=5*v && u<=5*v+5; // Overlapping blocks.
                if (fixture==13) present = (v==0 && u<65) || (v==1 && u>0 && u<=65); // Sparse witness words.
                // All vertices core, but two proven cliques joined by a dissimilar edge.
                if (fixture==16) present=(v==0 && u<6) || (v==1 && u>=6 && u<12)
                    || (v==2 && (u==5 || u==6));
                // Noncontiguous completed clique IDs interspersed with a residual component.
                if (fixture==17) present=(v==0 && u<18 && u%3==0)
                    || (v==1 && u<18 && u%3==1) || (v==2 && u<18 && u%3==2)
                    || (v==3 && (u==1 || u==2));
                if (fixture==14 || fixture==15) {
                    present = v==0 && u<6;
                    unsigned next_vertex=6, next_witness=1;
                    const unsigned extra[6]={0,0,1,4,5,6};
                    for (unsigned a=0; a<6; ++a) {
                        const auto count=fixture==14 ? extra[a] : (a==0 ? 0U : 14U);
                        for (unsigned j=0; j<count; ++j,++next_vertex,++next_witness)
                            if (v==next_witness && (u==a || u==next_vertex)) present=true;
                    }
                }
                if (present) edges.emplace_back(u,v);
            }
            const auto dir = std::filesystem::path(argv[1])/std::to_string(fixture);
            std::filesystem::create_directories(dir/"edge");
            {
                std::ofstream schema(dir/"base.txt"), relation(dir/"edge/0.txt");
                schema << "2\nA " << n << "\nB " << m << "\n1\n0 1 " << edges.size() << '\n';
                relation << "0 1 " << edges.size() << '\n';
                for (const auto& e : edges) relation << e.first << ' ' << e.second << '\n';
            }
            const auto graph = HinGraph::load(dir);
            graph.save_binary(dir/"legacy.bri");
            double organization_ms=0;
            const auto measured_graph=HinGraph::load(dir,&organization_ms);
            measured_graph.save_binary(dir/"measured.bri");
            require(organization_ms>=0, "invalid offline compute timer");
            for (std::size_t rid=0; rid<graph.relations().size(); ++rid)
                require(graph.relations()[rid].forward==measured_graph.relations()[rid].forward &&
                        graph.relations()[rid].reverse==measured_graph.relations()[rid].reverse,
                        "measured loader changed graph");
            auto enhanced=HinGraph::load_binary(dir/"legacy.bri");
            enhanced.prepare_roundtrip_metadata();
            enhanced.save_binary(dir/"enhanced.bri");
            enhanced=HinGraph::load_binary(dir/"enhanced.bri");
            for (const auto* p : {"A-B-A", "B-A-B", "A-B-A-B-A"}) {
                const auto parsed=parse_meta_path(graph,p);
                const auto original=FactorIndex::build(graph,parsed);
                const auto prepared=FactorIndex::build(enhanced,parsed);
                require(prepared.stats().used_roundtrip_metadata == (parsed.size()==3),
                        "roundtrip fast-path routing");
                for (VertexId v=0; v<original.vertex_count(); ++v)
                    require(original.degree(v)==prepared.degree(v) &&
                            original.collect_closed_neighborhood(v)==prepared.collect_closed_neighborhood(v),
                            "roundtrip neighborhood mismatch");
                for (VertexId w=0; w<original.center_count(); ++w)
                    require(original.degree_ordered_posting(w)==prepared.degree_ordered_posting(w),
                            "roundtrip order mismatch");
            }
            for (const auto* specification : {"A-B-A", "A-B-A-B-A"}) {
                const auto path = parse_meta_path(graph, specification);
                const auto factor = FactorIndex::build(graph, path);
                const auto prepared_factor = FactorIndex::build(enhanced,path);
                const auto relations = FactorIndex::build(graph,path,false);
                require(relations.stats().degree_merge_entries_read==0, "relation view expanded degrees");
                const auto expected = oracle_neighborhoods(graph,path);
                verify_mask_bounds(prepared_factor,expected,SimilarityThreshold::parse("0.5"),masks);
                for (VertexId v=0; v<n; ++v) {
                    require(factor.degree(v)==expected[v].size(), "degree builder mismatch");
                    require(factor.collect_closed_neighborhood(v)==expected[v], "factor neighborhood mismatch");
                }
                for (const std::uint64_t budget : {0ULL, 1ULL, 96ULL, 1024ULL, 1048576ULL}) {
                    for (const unsigned bounds : {0U,1U,2U,3U,4U,5U,6U,7U}) {
                    ExactNeighborhoodCache cache(factor,budget,bounds!=0,bounds==2 || bounds==4,bounds==3 || bounds==4,bounds==5,bounds>=6,bounds==7);
                    for (VertexId u=0; u<n; ++u) {
                        cache.activate(u);
                        for (VertexId v=0; v<n; ++v) {
                            const auto c = common(expected[u], expected[v]);
                            std::uint64_t scan_limit=0;
                            if (bounds>=6) for (auto w:factor.witnesses(v)) scan_limit+=factor.posting(w).size();
                            for (const std::uint64_t required : {std::uint64_t{0},c,c+1,std::uint64_t{n+1}}) {
                                const auto before=cache.stats().streaming_posting_entries;
                                require(cache.check(v,required)==(c>=required), "cache intersection mismatch");
                                if (bounds>=6) require(cache.stats().streaming_posting_entries-before<=scan_limit,
                                                       "single pass rescanned a posting");
                                ++predicates;
                            }
                        }
                    }
                    require(cache.stats().peak_bytes + cache.stats().pair_bound_bytes <= budget, "cache budget exceeded");
                    require(cache.stats().witness_bitmap_bytes <= budget, "witness bitmap budget exceeded");
                    evictions += cache.stats().evictions;
                    bitmap_checks += cache.stats().bitmap_checks;
                    list_checks += cache.stats().list_checks;
                    streaming_checks += cache.stats().streaming_checks;
                    pair_bound_hits += cache.stats().pair_bound_hits;
                    equal_factor_checks += cache.stats().equal_factor_checks;
                    witness_accepts += cache.stats().witness_bound_accepts;
                    witness_rejects += cache.stats().witness_bound_rejects;
                    witness_hits += cache.stats().witness_count_hits;
                    witness_bitmap_checks += cache.stats().witness_bitmap_checks;
                    if (bounds>=6) {
                        require(cache.stats().witness_counts_built==0 && cache.stats().witness_bound_checks==0,
                                "single pass performed witness pre-scan");
                        single_complete+=cache.stats().single_pass_complete;
                        single_accept+=cache.stats().single_pass_early_accepts;
                        single_reject+=cache.stats().single_pass_early_rejects;
                    }
                    if (bounds==7) {
                        lean_sparse_clears+=cache.stats().activation_sparse_words_cleared;
                        lean_full_writes+=cache.stats().activation_full_words_written;
                    }
                    }
                    for (const auto* text : {"0.2","0.5","0.7","0.9","1.0"}) for (const std::uint64_t mu : {1ULL,2ULL,5ULL,300ULL}) {
                        const auto eps = SimilarityThreshold::parse(text);
                        const auto reference = oracle_clustering(expected,eps,mu+1); // Engine mu excludes self.
                        verify_ordered(prepared_factor,eps,mu+1,budget,expected,reference);
                        ++ordered_cases;
                        if (mu == 5) {
                            // Server mu=5 includes self. Exercise the legacy BRI path too.
                            verify_ordered(factor,eps,5,budget,expected,oracle_clustering(expected,eps,5));
                            ++ordered_cases;
                            ++cluster_cases;
                        }
                        compare(run_pscan_on_fli(factor,eps,mu,budget),reference);
                        // Unchanged pSCAN processing with old neighborhood engine.
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,false),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::SeedOnly),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::SkipCertified),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::WitnessBounds),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::AdaptiveWitnessBounds),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,false,BlockExecutionMode::AdaptiveWitnessBounds),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::WitnessBitmaps),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::WitnessExclusion),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::LazyNoWitness),reference);
                        compare(run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::LazyAlwaysExclusion),reference);
                        const auto fresh=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreConnectivity);
                        const auto prefix=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,
                                                          BlockExecutionMode::CoreConnectivity,false,true);
                        compare(prefix,reference);
                        const auto reuse=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,
                                                         BlockExecutionMode::CoreConnectivity,false,true,true);
                        compare(reuse,reference);
                        require(reuse.stats.exact_similarity_checks==prefix.stats.exact_similarity_checks,
                                "witness reuse changed the number of similarity requests");
                        require(prefix.stats.exact_similarity_checks==fresh.stats.exact_similarity_checks,
                                "witness prefix changed the number of similarity requests");
                        require(prefix.stats.adaptive_cache.witness_entries_read<=
                                fresh.stats.adaptive_cache.witness_entries_read,
                                "witness prefix increased posting visits");
                        const auto reverse=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,
                                                           BlockExecutionMode::CoreConnectivity,true);
                        compare(reverse,reference);
                        require(reverse.stats.exact_similarity_checks==fresh.stats.exact_similarity_checks,
                                "reverse witness counts changed the similarity request sequence size");
                        require(reverse.stats.adaptive_cache.reverse_witness_units*4<=
                                fresh.stats.adaptive_cache.witness_entries_read,
                                "reverse cluster sweep exceeded its work allowance");
                        compare(fresh,reference);
                        const auto single=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreSinglePass);
                        compare(single,reference);
                        const auto lean=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreSinglePassLean);
                        compare(lean,reference);
                        compare(run_pscan_on_fli(prepared_factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreSinglePassLean),reference);
                        lean_cases+=2;
                        const auto& x=single.stats.adaptive_cache;
                        const auto& y=lean.stats.adaptive_cache;
                        require(x.hits==y.hits && x.misses==y.misses && x.evictions==y.evictions &&
                                x.posting_entries==y.posting_entries && x.streaming_posting_entries==y.streaming_posting_entries &&
                                x.single_pass_complete==y.single_pass_complete && x.single_pass_partial==y.single_pass_partial &&
                                x.activation_calls==y.activation_calls, "lean changed cache/scanning policy");
                        require(y.activation_full_words_written+y.activation_sparse_words_cleared<=x.activation_full_words_written &&
                                y.streaming_bound_evaluations<=x.streaming_bound_evaluations, "lean increased maintenance work");
                        compare(run_pscan_on_fli(prepared_factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreSinglePass),reference);
                        require(single.stats.block_core_vertices==fresh.stats.block_core_vertices &&
                                single.stats.certified_blocks==fresh.stats.certified_blocks,
                                "single pass changed core block certificates");
                        compare(run_pscan_on_fli(prepared_factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::CoreConnectivity),reference);
                        const auto regional=run_region_completion(relations,eps,mu,budget);
                        compare(regional.clustering,reference);
                        ++region_cases;
                        resolved_cases+=regional.regions.completed_core_vertices>0;
                        fallback_cases+=regional.regions.residual_vertices>0;
                        require(regional.regions.completed_core_vertices
                            +regional.regions.completed_noncore_vertices
                            +regional.regions.residual_vertices==factor.vertex_count(), "region partition");
                        require(regional.regions.avoided_degree_merge_entries
                            +regional.regions.residual_degree_merge_entries
                            ==factor.stats().degree_merge_entries_read, "degree work accounting");
                        if ((fixture==16 || fixture==17) && std::string(specification)=="A-B-A"
                            && eps.numerator==1 && eps.denominator==2 && mu==5)
                            require(regional.regions.residual_vertices==12, "merged unproven bridge");
                        const auto old=run_pscan_on_fli(factor,eps,mu,budget,nullptr,nullptr,true,BlockExecutionMode::WitnessExclusion);
                        require(fresh.stats.block_core_vertices>=old.stats.block_core_vertices,
                                "connectivity certificate lost old cores");
                        if (fresh.stats.block_core_vertices>old.stats.block_core_vertices) ++new_core_cases;
                        cluster_cases += 22;
                    }
                }
                std::cout << "fixture=" << fixture << " path=" << specification << " passed\n";
            }
        }
        require(new_core_cases>0, "stronger certificate never exercised");
        std::cout << "ordered_v2_cases=" << ordered_cases << "\nordered_v2_spill_cases=2\n";
        std::cout << "ordered_v3a1_cases=" << ordered_cases
                  << "\nordered_v3a2_cases=" << ordered_cases
                  << "\nordered_v3a_spill_cases=4\n";
        std::cout << "ordered_v3a4s_cases=" << ordered_cases
                  << "\nordered_v3a4d_cases=" << ordered_cases
                  << "\nordered_v3a4_spill_cases=4\n";
        require(masks.mixed && masks.skipped && masks.tighter && masks.repeats,
                "missing mask upper-bound coverage");
        std::cout << "mask_audit_pairs=" << masks.pairs << "\nmask_audit_mixed=" << masks.mixed
                  << "\nmask_audit_skipped=" << masks.skipped << "\nmask_audit_tighter=" << masks.tighter
                  << "\nmask_audit_repeats=" << masks.repeats << '\n';
        std::cout << "ordered_v3a6_variants=5\nordered_v3a6_cases=" << 5*ordered_cases
                  << "\nordered_v3a6_spill_cases=10\n";
        std::cout << "ordered_v3a7cut_cases=" << ordered_cases << "\nordered_v3a7cut_spill_cases=2\n";
        std::cout << "slim_runs=" << slim_runs << '\n';
        std::cout << "component_runs=" << component_runs
                  << "\ncomponent_variants=" << ordered_ablations.size() << '\n';
        cluster_cases += 10*ordered_cases + component_runs;
        require(lean_sparse_clears>0 && lean_full_writes>0, "lean activation branch coverage");
        std::cout << "lean_cases=" << lean_cases << "\nlean_sparse_clears=" << lean_sparse_clears
                  << "\nlean_full_writes=" << lean_full_writes << '\n';
        require(single_complete>0 && single_accept>0 && single_reject>0, "single pass branch coverage");
        std::cout << "single_pass_complete=" << single_complete << "\nsingle_pass_early_accepts=" << single_accept
                  << "\nsingle_pass_early_rejects=" << single_reject << '\n';
        require(resolved_cases>0 && fallback_cases>0, "missing region branch coverage");
        std::cout << "region_cases=" << region_cases << "\nregion_resolved_cases=" << resolved_cases
                  << "\nregion_fallback_cases=" << fallback_cases << '\n';
        std::cout << "stronger_core_cases=" << new_core_cases << '\n';
        require(evictions>0 && bitmap_checks>0 && list_checks>0, "missing cache branch coverage");
        require(streaming_checks>0 && pair_bound_hits>0 && equal_factor_checks>0,
                "missing streaming or sharing branch coverage");
        require(witness_accepts>0 && witness_rejects>0 && witness_hits>0,
                "missing witness bound branch coverage");
        require(witness_bitmap_checks>0, "missing witness bitmap coverage");
        std::cout << "exact_predicates=" << predicates << "\ncluster_cases=" << cluster_cases
                  << "\nevictions=" << evictions << "\nbitmap_checks=" << bitmap_checks
                  << "\nlist_checks=" << list_checks << "\nstreaming_checks=" << streaming_checks
                  << "\npair_bound_hits=" << pair_bound_hits << "\nequal_factor_checks=" << equal_factor_checks
                  << "\nwitness_accepts=" << witness_accepts << "\nwitness_rejects=" << witness_rejects
                  << "\nwitness_hits=" << witness_hits
                  << "\nwitness_bitmap_checks=" << witness_bitmap_checks
                  << "\nall_passed=1\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "verify_adaptive_fli: " << e.what() << '\n'; return 1;
    }
}
