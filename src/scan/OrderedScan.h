#pragma once

#include "scan/PscanOnFli.h"
#include "scan/NeighborhoodMask.h"
#include "scan/OwnerSelection.h"
#include <functional>
#include <string_view>
#include <utility>

namespace hinscan {

enum class OrderedPhase { Qualification, Connection, Border };
enum class OrderedBounds { None, LargestPosting, Disjoint, Shared, Duplicate, EarlyCut, Slim };

// Only the component experiment selects a non-default arm. All use the
// A5-1024 schedule at public mu=5, except the named scheduler controls.
enum class Ablation {
    Full, NoEndpoint, NoContainment, Lean, NoOwnerUpper, NoOwner, NoLargest,
    NoBudget, NoBudgetShared, NoMask, NoBudgetMask, NoOwnerMask, NoSeed,
    NoStar, NoReuse, ForcePrefix
};
inline constexpr std::array<std::pair<std::string_view,Ablation>,16> ordered_ablations{{
    {"full",Ablation::Full}, {"no_endpoint",Ablation::NoEndpoint},
    {"no_containment",Ablation::NoContainment}, {"lean",Ablation::Lean},
    {"no_owner_upper",Ablation::NoOwnerUpper}, {"no_owner",Ablation::NoOwner},
    {"no_largest",Ablation::NoLargest}, {"no_budget",Ablation::NoBudget},
    {"no_budget_shared",Ablation::NoBudgetShared}, {"no_mask",Ablation::NoMask},
    {"no_budget_mask",Ablation::NoBudgetMask}, {"no_owner_mask",Ablation::NoOwnerMask},
    {"no_seed",Ablation::NoSeed}, {"no_star",Ablation::NoStar},
    {"no_reuse",Ablation::NoReuse}, {"force_prefix",Ablation::ForcePrefix}
}};

struct OrderedStats {
#ifdef HINSCAN_A8_AUDIT
    // Snapshot consumed synchronously by the isolated trace target only.
    std::uint64_t observed_prefix=0, observed_stream=0, observed_full=0, observed_units=0;
    std::uint64_t observed_mask=0, observed_cache=0, observed_required=0;
#endif
    MaskStats mask;
    PilotStats pilot;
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
                                  MaskMode mask = MaskMode::Off,
                                  Ablation arm = Ablation::Full);

}  // namespace hinscan
