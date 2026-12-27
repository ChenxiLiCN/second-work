#include "hin/HinGraph.h"
#include "index/FactorIndex.h"
#include "scan/PscanOnFli.h"
#ifdef HINSCAN_ORDERED_BOUNDS
#include "scan/OrderedScan.h"
#ifndef HINSCAN_ORDERED_MASK
#define HINSCAN_ORDERED_MASK Off
#endif
#endif
#include "scan/QueryProfile.h"
#include <chrono>
#include <iostream>
#include <stdexcept>

#ifndef HINSCAN_BLOCK_MODE
#define HINSCAN_BLOCK_MODE 0
#endif
#ifndef HINSCAN_CACHE_MIB
#define HINSCAN_CACHE_MIB 32
#endif
#ifndef HINSCAN_REVERSE_WITNESS
#define HINSCAN_REVERSE_WITNESS 0
#endif
#ifndef HINSCAN_WITNESS_PREFIX
#define HINSCAN_WITNESS_PREFIX 0
#endif
#ifndef HINSCAN_WITNESS_REUSE
#define HINSCAN_WITNESS_REUSE 0
#endif

// Always a first-path query: no FLI, class index, similarity file, or query
// result is read or persisted. Only the schema-independent BRI is persistent.
int main(int argc, char** argv) {
#ifdef HINSCAN_A5_COMPONENTS
    if (argc != 7) {
        std::cerr << "Usage: " << argv[0]
                  << " <base.bri> <meta-path> <epsilon> 5 <output-directory> <arm>\n";
        return 2;
    }
#else
    if (argc != 6) {
        std::cerr << "Usage: " << argv[0]
                  << " <base.bri> <meta-path> <epsilon> <mu> <output-directory>\n";
        return 2;
    }
#endif
    try {
        using Clock = std::chrono::steady_clock;
        auto ms = [](auto duration) { return std::chrono::duration<double, std::milli>(duration).count(); };
        const auto start = Clock::now();
        hinscan::profile::reset();
        const auto threshold = hinscan::SimilarityThreshold::parse(argv[3]);
        const std::string mu_text = argv[4];
        if (mu_text.empty() || mu_text.find_first_not_of("0123456789") != std::string::npos)
            throw std::invalid_argument("mu must be a positive integer");
        const auto mu = std::stoull(mu_text);
        const auto pscan_mu = hinscan::pscan_mu_from_hinscan(mu);
#ifdef HINSCAN_ORDERED_BOUNDS
        auto arm=hinscan::Ablation::Full;
#ifdef HINSCAN_A5_COMPONENTS
        if (mu!=5) throw std::invalid_argument("A5 ablation requires mu=5");
        bool found=false;
        for (const auto& config : hinscan::ordered_ablations) {
            if (config.first==argv[6]) {
                arm=config.second;
                found=true;
                break;
            }
        }
        if (!found) throw std::invalid_argument("unknown A5 ablation arm");
#endif
#endif
        const auto graph = hinscan::HinGraph::load_binary(argv[1]);
        const auto path = hinscan::parse_meta_path(graph, argv[2]);
#ifdef HINSCAN_ORDERED_BOUNDS
        for (std::size_t i = 1; i < path.size(); ++i) {
            if (path[i-1] == path[i])
                throw std::invalid_argument("ordered queries require inverse cross-type relations");
        }
#endif
        const auto loaded = Clock::now();
        const auto factor = hinscan::FactorIndex::build(graph, path);
        const auto built = Clock::now();
#ifdef HINSCAN_ORDERED_BOUNDS
        hinscan::OrderedStats ordered;
        const auto result = hinscan::run_ordered_scan(factor, threshold, mu,
            HINSCAN_CACHE_MIB * 1024ULL * 1024, ordered, {},
            hinscan::OrderedBounds::HINSCAN_ORDERED_BOUNDS,
            hinscan::MaskMode::HINSCAN_ORDERED_MASK,arm);
#else
        const auto result = hinscan::run_pscan_on_fli(factor, threshold, pscan_mu,
            HINSCAN_CACHE_MIB * 1024ULL * 1024, nullptr, nullptr, true,
            static_cast<hinscan::BlockExecutionMode>(HINSCAN_BLOCK_MODE),
            HINSCAN_REVERSE_WITNESS != 0, HINSCAN_WITNESS_PREFIX != 0,
            HINSCAN_WITNESS_REUSE != 0);
#endif
        const auto queried = Clock::now();
        hinscan::write_pscan_on_fli_results(argv[5], argv[3], mu, result);
        const auto saved = Clock::now();
        const auto& f = factor.stats();
        const auto& q = result.stats;
#ifdef HINSCAN_A5_COMPONENTS
        std::cout << "component_arm=" << argv[6] << '\n';
#endif
#ifdef HINSCAN_ORDERED_BOUNDS
        std::cout << "algorithm=" << HINSCAN_ORDERED_NAME << '\n'
                  << "pilot_owner_selected=" << ordered.pilot.enabled << '\n'
                  << "pilot_sources=" << ordered.pilot.sources << '\n'
                  << "pilot_queries=" << ordered.pilot.queries << '\n'
                  << "pilot_viable=" << ordered.pilot.viable << '\n'
                  << "pilot_accepts=" << ordered.pilot.accepts << '\n'
                  << "pilot_rejects=" << ordered.pilot.rejects << '\n'
                  << "pilot_work=" << ordered.pilot.work << '\n'
                  << "pilot_limit=" << ordered.pilot.limit << '\n'
                  << "pilot_incomplete=" << ordered.pilot.incomplete << '\n'
                  << "pilot_buckets=" << ordered.pilot.buckets << '\n'
                  << "pilot_ms=" << ordered.pilot.ms << '\n'
                  << "early_probes=" << ordered.early_probes << '\n'
                  << "early_skips=" << ordered.early_skips << '\n'
                  << "mask_build_ms=" << ordered.mask.build_ms << '\n'
                  << "mask_rows0=" << ordered.mask.rows0 << '\n'
                  << "mask_rows64=" << ordered.mask.rows64 << '\n'
                  << "mask_rows256=" << ordered.mask.rows256 << '\n'
                  << "mask_rows1024=" << ordered.mask.rows1024 << '\n'
                  << "mask_data_bytes=" << ordered.mask.data_bytes << '\n'
                  << "mask_meta_bytes=" << ordered.mask.meta_bytes << '\n'
                  << "mask_partition_bytes=" << ordered.mask.partition_bytes << '\n'
                  << "mask_build_entries=" << ordered.mask.build_entries << '\n'
                  << "mask_build_words=" << ordered.mask.build_words << '\n'
                  << "mask_partition_updates=" << ordered.mask.partition_updates << '\n'
                  << "mask_tests=" << ordered.mask.tests << '\n'
                  << "mask_skipped=" << ordered.mask.skipped << '\n'
                  << "mask_mixed=" << ordered.mask.mixed << '\n'
                  << "mask_read_words=" << ordered.mask.read_words << '\n'
                  << "mask_rejects=" << ordered.mask.rejects << '\n'
                  << "mask_qualify_rejects=" << ordered.mask.qualify_rejects << '\n'
                  << "mask_connect_rejects=" << ordered.mask.connect_rejects << '\n'
                  << "mask_border_rejects=" << ordered.mask.border_rejects << '\n'
                  << "posting_accepts=" << ordered.posting_accepts << '\n'
                  << "disjoint_accepts=" << ordered.disjoint_accepts << '\n'
                  << "disjoint_rejects=" << ordered.disjoint_rejects << '\n'
                  << "qualify_predicates=" << ordered.qualify_predicates << '\n'
                  << "endpoint_accepts=" << ordered.endpoint_accepts << '\n'
                  << "containment_accepts=" << ordered.containment_accepts << '\n'
                  << "initial_accepts=" << ordered.initial_accepts << '\n'
                  << "qualify_prefix_checks=" << ordered.qualify_prefix_checks << '\n'
                  << "qualify_prefix_reads=" << ordered.qualify_prefix_reads << '\n'
                  << "qualify_full_checks=" << ordered.qualify_full_checks << '\n'
                  << "shared_entries_saved=" << q.adaptive_cache.shared_entries_saved << '\n'
                  << "budget_updates=" << q.adaptive_cache.budget_updates << '\n'
                  << "budget_accepts=" << q.adaptive_cache.budget_accepts << '\n'
                  << "budget_rejects=" << q.adaptive_cache.budget_rejects << '\n'
                  << "summary_bytes=" << ordered.summary_bytes << '\n'
                  << "summary_ms=" << ordered.summary_ms << '\n'
                  << "target_vertices=" << factor.vertex_count() << '\n'
                  << "order_bytes=" << ordered.order_bytes << '\n'
                  << "order_ms=" << ordered.order_ms << '\n'
                  << "qualification_ms=" << ordered.qualification_ms << '\n'
                  << "connection_ms=" << ordered.connection_ms << '\n'
                  << "membership_ms=" << ordered.membership_ms << '\n'
                  << "qualify_checks=" << ordered.qualify_checks << '\n'
                  << "connect_checks=" << ordered.connect_checks << '\n'
                  << "border_checks=" << ordered.border_checks << '\n'
                  << "qualify_candidates=" << ordered.qualify_candidates << '\n'
                  << "connect_candidates=" << ordered.connect_candidates << '\n'
                  << "border_candidates=" << ordered.border_candidates << '\n'
                  << "incoming_decisions=" << ordered.incoming << '\n'
                  << "covered_pairs=" << ordered.covered << '\n'
                  << "cut_skipped=" << ordered.cut_skipped << '\n'
                  << "same_component=" << ordered.same_component << '\n'
                  << "positive_capacity=" << ordered.capacity << '\n'
                  << "peak_saved=" << ordered.peak_saved << '\n'
                  << "positive_bytes=" << ordered.positive_bytes << '\n'
                  << "boundary_bytes=" << ordered.boundary_bytes << '\n'
                  << "core_view_bytes=" << ordered.core_view_bytes << '\n'
                  << "spilled_rows=" << ordered.spilled_rows << '\n'
                  << "spill_owned_pairs=" << ordered.spill_owned_pairs << '\n'
                  << "rechecks=" << ordered.rechecks << '\n'
                  << "connect_rechecks=" << ordered.connect_rechecks << '\n'
                  << "border_rechecks=" << ordered.border_rechecks << '\n';
#endif
#ifdef HINSCAN_SHARED_GROUPS
        if (!q.shared_groups) throw std::logic_error("missing shared group diagnostic");
        hinscan::write_shared_group_report(*q.shared_groups,argv[5]);
        std::cout<<"shared_group_diagnostic=1\n";
#endif
#ifdef HINSCAN_HOTSPOTS
        if (!q.adaptive_cache.hotspots) throw std::logic_error("missing diagnostic trace");
        const auto report_start=Clock::now();
        hinscan::write_hotspot_report(factor,*q.adaptive_cache.hotspots,argv[5]);
        std::cout<<"hotspot_diagnostic=1\nhotspot_report_ms="<<ms(Clock::now()-report_start)<<'\n';
#endif
        std::cout << "index_mode=base_relation_on_demand_fli\n"
                  << "semantics_version=hinscan_nonindependent_v1\n"
                  << "mu_counts_self=1\nmu=" << mu << '\n'
                  << "pscan_other_mu=" << pscan_mu << '\n'
                  << "role_ms=" << q.role_ms << '\n'
                  << "role_postings_built=" << q.role_postings_built << '\n'
                  << "role_posting_entries=" << q.role_posting_entries << '\n'
                  << "role_witness_entries=" << q.role_witness_entries << '\n'
                  << "role_workspace_bytes=" << q.role_workspace_bytes << '\n'
                  << "online_compute_ms=" << ms(queried-loaded) << '\n'
                  << "block_mode=" << HINSCAN_BLOCK_MODE << '\n'
                  << "single_pass=" << (HINSCAN_BLOCK_MODE >= 10 && HINSCAN_BLOCK_MODE <= 13) << '\n'
                  << "lean_workspaces=" << (HINSCAN_BLOCK_MODE >= 11 && HINSCAN_BLOCK_MODE <= 13) << '\n'
                  << "resumable_neighborhoods=" << (HINSCAN_BLOCK_MODE == 13) << '\n'
                  << "anchor_filter=" << (HINSCAN_BLOCK_MODE == 12) << '\n'
                  << "anchor_prepare_ms=" << q.anchor.prepare_ms << '\n'
                  << "anchor_filter_ms=" << q.anchor.filter_ms << '\n'
                  << "anchor_calls=" << q.anchor.calls << '\n'
                  << "anchor_ineligible=" << q.anchor.ineligible << '\n'
                  << "anchor_no_anchor=" << q.anchor.no_anchor << '\n'
                  << "anchor_eligible=" << q.anchor.eligible << '\n'
                  << "anchor_rejects=" << q.anchor.rejects << '\n'
                  << "anchor_fallbacks=" << q.anchor.fallbacks << '\n'
                  << "anchor_same_anchor=" << q.anchor.same_anchor << '\n'
                  << "anchor_cache_hits=" << q.anchor.cache_hits << '\n'
                  << "anchor_cache_misses=" << q.anchor.cache_misses << '\n'
                  << "anchor_replacements=" << q.anchor.replacements << '\n'
                  << "anchor_resumed=" << q.anchor.resumed << '\n'
                  << "anchor_cached_rejects=" << q.anchor.cached_rejects << '\n'
                  << "anchor_cached_fallbacks=" << q.anchor.cached_fallbacks << '\n'
                  << "anchor_comparisons=" << q.anchor.comparisons << '\n'
                  << "anchor_entries_advanced=" << q.anchor.entries_advanced << '\n'
                  << "anchor_selection_entries=" << q.anchor.selection_entries << '\n'
                  << "anchor_vertices=" << q.anchor.anchored_vertices << '\n'
                  << "anchor_coverage_55_vertices=" << q.anchor.coverage_55_vertices << '\n'
                  << "anchor_coverage_75_vertices=" << q.anchor.coverage_75_vertices << '\n'
                  << "anchor_mapping_bytes=" << q.anchor.mapping_bytes << '\n'
                  << "anchor_state_bytes=" << q.anchor.state_bytes << '\n'
                  << "used_roundtrip_metadata=" << f.used_roundtrip_metadata << '\n'
                  << "cache_budget_mib=" << HINSCAN_CACHE_MIB << '\n'
                  << "block_discovery_ms=" << q.block_discovery_ms << '\n'
                  << "certified_blocks=" << q.certified_blocks << '\n'
                  << "block_core_vertices=" << q.block_core_vertices << '\n'
                  << "block_incidences=" << q.block_incidences << '\n'
                  << "block_workspace_bytes=" << q.block_workspace_bytes << '\n'
                  << "block_prefix_entries_skipped=" << q.block_prefix_entries_skipped << '\n'
                  << "seed_component_entries_skipped=" << q.seed_component_entries_skipped << '\n'
                  << "final_core_entries_skipped=" << q.final_core_entries_skipped << '\n'
                  << "candidate_vertices_emitted=" << q.candidate_vertices_emitted << '\n'
                  << "candidate_posting_entries_read=" << q.degree_bucket_posting_entries_read << '\n'
                  << "certificate_entries=" << q.sparse_certificate_entries << '\n'
                  << "certificate_bytes=" << q.sparse_certificate_table_bytes << '\n'
                  << "core_vertices=" << q.core_vertices << '\n'
                  << "clusters=" << q.clusters << '\n'
                  << "base_relation_load_ms=" << ms(loaded-start) << '\n'
                  << "on_demand_fli_build_ms=" << ms(built-loaded) << '\n'
                  << "half_expansion_ms=" << f.half_expansion_ms << '\n'
                  << "degree_compute_ms=" << f.degree_compute_ms << '\n'
                  << "posting_order_ms=" << f.posting_order_ms << '\n'
                  << "query_call_ms=" << ms(queried-built) << '\n'
                  << "prune_ms=" << q.prune_ms << '\n'
                  << "core_ms=" << q.core_ms << '\n'
                  << "noncore_ms=" << q.noncore_ms << '\n'
                  << "output_write_ms=" << ms(saved-queried) << '\n'
                  << "online_with_output_ms=" << ms(saved-start) << '\n'
                  << "adaptive_generation_ms=" << q.adaptive_cache.generation_ms << '\n'
                  << "adaptive_peak_bytes=" << q.adaptive_cache.peak_bytes << '\n'
                  << "adaptive_workspace_bytes=" << q.adaptive_workspace_bytes << '\n'
                  << "adaptive_posting_entries=" << q.adaptive_cache.posting_entries << '\n'
                  << "adaptive_hits=" << q.adaptive_cache.hits << '\n'
                  << "adaptive_misses=" << q.adaptive_cache.misses << '\n'
                  << "adaptive_evictions=" << q.adaptive_cache.evictions << '\n'
                  << "adaptive_distinct_factor_rows=" << q.adaptive_cache.distinct_factor_rows << '\n'
                  << "adaptive_equal_factor_checks=" << q.adaptive_cache.equal_factor_checks << '\n'
                  << "adaptive_pair_bound_hits=" << q.adaptive_cache.pair_bound_hits << '\n'
                  << "adaptive_pair_bound_bytes=" << q.adaptive_cache.pair_bound_bytes << '\n'
                  << "adaptive_streaming_checks=" << q.adaptive_cache.streaming_checks << '\n'
                  << "single_pass_complete=" << q.adaptive_cache.single_pass_complete << '\n'
                  << "resume_checks=" << q.adaptive_cache.resume_checks << '\n'
                  << "resume_hits=" << q.adaptive_cache.resume_hits << '\n'
                  << "resume_new_rows=" << q.adaptive_cache.resume_new_rows << '\n'
                  << "resume_replay_units=" << q.adaptive_cache.resume_replay_units << '\n'
                  << "resume_new_entries=" << q.adaptive_cache.resume_new_entries << '\n'
                  << "resume_skipped_prefix_entries=" << q.adaptive_cache.resume_skipped_prefix_entries << '\n'
                  << "resume_partial_saves=" << q.adaptive_cache.resume_partial_saves << '\n'
                  << "resume_partial_drops=" << q.adaptive_cache.resume_partial_drops << '\n'
                  << "resume_partial_evictions=" << q.adaptive_cache.resume_partial_evictions << '\n'
                  << "resume_promotions=" << q.adaptive_cache.resume_promotions << '\n'
                  << "resume_left_completions=" << q.adaptive_cache.resume_left_completions << '\n'
                  << "resume_replay_ms=" << q.adaptive_cache.resume_replay_ms << '\n'
                  << "resume_save_ms=" << q.adaptive_cache.resume_save_ms << '\n'
                  << "single_pass_partial=" << q.adaptive_cache.single_pass_partial << '\n'
                  << "activation_calls=" << q.adaptive_cache.activation_calls << '\n'
                  << "activation_full_words_written=" << q.adaptive_cache.activation_full_words_written << '\n'
                  << "activation_sparse_words_cleared=" << q.adaptive_cache.activation_sparse_words_cleared << '\n'
                  << "streaming_bound_evaluations=" << q.adaptive_cache.streaming_bound_evaluations << '\n'
                  << "streaming_duplicate_visits=" << q.adaptive_cache.streaming_duplicate_visits << '\n'
                  << "single_pass_early_accepts=" << q.adaptive_cache.single_pass_early_accepts << '\n'
                  << "single_pass_early_rejects=" << q.adaptive_cache.single_pass_early_rejects << '\n'
                  << "adaptive_list_checks=" << q.adaptive_cache.list_checks << '\n'
                  << "adaptive_bitmap_checks=" << q.adaptive_cache.bitmap_checks << '\n'
                  << "adaptive_full_checks=" << (q.adaptive_cache.streaming_checks + q.adaptive_cache.list_checks + q.adaptive_cache.bitmap_checks) << '\n'
                  << "adaptive_intersection_units=" << q.adaptive_cache.intersection_units << '\n'
                  << "adaptive_streaming_entries=" << q.adaptive_cache.streaming_posting_entries << '\n'
                  << "adaptive_streaming_ms=" << q.adaptive_cache.streaming_ms << '\n'
                  << "adaptive_factor_sharing_ms=" << q.adaptive_cache.factor_sharing_ms << '\n'
                  << "witness_bound_checks=" << q.adaptive_cache.witness_bound_checks << '\n'
                  << "witness_bound_accepts=" << q.adaptive_cache.witness_bound_accepts << '\n'
                  << "witness_bound_rejects=" << q.adaptive_cache.witness_bound_rejects << '\n'
                  << "witness_count_hits=" << q.adaptive_cache.witness_count_hits << '\n'
                  << "witness_counts_built=" << q.adaptive_cache.witness_counts_built << '\n'
                  << "witness_entries_read=" << q.adaptive_cache.witness_entries_read << '\n'
                  << "reverse_witness=" << HINSCAN_REVERSE_WITNESS << '\n'
                  << "reverse_witness_units=" << q.adaptive_cache.reverse_witness_units << '\n'
                  << "reverse_witness_completions=" << q.adaptive_cache.reverse_witness_completions << '\n'
                  << "reverse_witness_hits=" << q.adaptive_cache.reverse_witness_hits << '\n'
                  << "witness_prefix=" << HINSCAN_WITNESS_PREFIX << '\n'
                  << "witness_prefix_stops=" << q.adaptive_cache.witness_prefix_stops << '\n'
                  << "witness_prefix_resumes=" << q.adaptive_cache.witness_prefix_resumes << '\n'
                  << "witness_reuse=" << HINSCAN_WITNESS_REUSE << '\n'
                  << "witness_reuse_checks=" << q.adaptive_cache.witness_reuse_checks << '\n'
                  << "witness_reuse_rejects=" << q.adaptive_cache.witness_reuse_rejects << '\n'
                  << "witness_bitmap_bytes=" << q.adaptive_cache.witness_bitmap_bytes << '\n'
                  << "witness_bitmap_build_ms=" << q.adaptive_cache.witness_bitmap_build_ms << '\n'
                  << "witness_bitmap_build_entries=" << q.adaptive_cache.witness_bitmap_build_entries << '\n'
                  << "witness_bitmap_checks=" << q.adaptive_cache.witness_bitmap_checks << '\n'
                  << "witness_bitmap_words=" << q.adaptive_cache.witness_bitmap_words << '\n'
                  << "witness_exclusion_rejects=" << q.adaptive_cache.witness_exclusion_rejects << '\n'
                  << "exact_similarity_checks=" << q.exact_similarity_checks << '\n'
                  << "projected_edges=" << f.exact_projected_edges << '\n';
        hinscan::profile::write(std::cout);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "bri_query_index: " << error.what() << '\n';
        return 1;
    }
}
