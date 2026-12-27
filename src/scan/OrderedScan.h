#pragma once

#include "scan/PscanOnFli.h"
#include "scan/NeighborhoodMask.h"
#include <functional>

namespace hinscan {

enum class OrderedPhase { Qualification, Connection, Border };
enum class OrderedBounds { None, LargestPosting, Disjoint, Shared, Duplicate, EarlyCut };

struct OrderedStats {
    MaskStats mask;
    std::uint64_t early_probes = 0, early_skips = 0;
    std::uint64_t qualify_checks = 0, connect_checks = 0, border_checks = 0;
    std::uint64_t qualify_candidates = 0, connect_candidates = 0, border_candidates = 0;
    std::uint64_t incoming = 0, covered = 0, cut_skipped = 0, same_component = 0;
    std::uint64_t capacity = 0, peak_saved = 0, saved = 0, spilled_rows = 0;
    std::uint64_t spill_owned_pairs = 0, rechecks = 0, connect_rechecks = 0, border_rechecks = 0;
    std::uint64_t positive_bytes = 0, boundary_bytes = 0, core_view_bytes = 0, order_bytes = 0;
    double order_ms = 0, qualification_ms = 0, connection_ms = 0, membership_ms = 0;
    std::uint64_t posting_accepts = 0, disjoint_accepts = 0, disjoint_rejects = 0;
    std::uint64_t qualify_predicates = 0, summary_bytes = 0;
    std::uint64_t endpoint_accepts = 0, containment_accepts = 0, initial_accepts = 0;
    std::uint64_t qualify_prefix_checks = 0, qualify_prefix_reads = 0, qualify_full_checks = 0;
    double summary_ms = 0;
};

// Optional per-pair observer is used only by the small-graph verifier.
using OrderedObserver = std::function<void(VertexId, VertexId, OrderedPhase, bool)>;

// Public mu includes self. The bounded positive buffers belong to this query.
PscanOnFliResult run_ordered_scan(const FactorIndex& index, const SimilarityThreshold& threshold,
                                  std::uint64_t mu, std::uint64_t cache_bytes,
                                  OrderedStats& stats, const OrderedObserver& observe = {},
                                  OrderedBounds bounds = OrderedBounds::None,
                                  MaskMode mask = MaskMode::Off);

}  // namespace hinscan
