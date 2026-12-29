#include "scan/OrderedScan.h"
#include "scan/ScanCommon.h"
#ifdef HINSCAN_A11_AUDIT
#include "scan/DeferredAudit.h"
#endif
#ifdef HINSCAN_A10_AUDIT
#include "scan/ProbeAudit.h"
#endif

#include <chrono>
#include <limits>
#include <random>
#include <stdexcept>

namespace hinscan {
namespace {
using Clock = std::chrono::steady_clock;
using Id = VertexId;
using Count = std::uint64_t;
constexpr Id none = std::numeric_limits<Id>::max();

double elapsed(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

// The graph has at most 2^32-1 vertices. Ordinary decimal thresholds fit
// the fast product below. Use the existing wide comparison otherwise.
bool enough(const SimilarityThreshold& eps, Count common, Count a, Count b) {
#if defined(__SIZEOF_INT128__)
    if (eps.denominator <= none) {
        __extension__ using Wide = unsigned __int128;
        const Wide x = common * eps.denominator;
        return x*x >= Wide(a*b) * (eps.numerator*eps.numerator);
    }
#endif
    return eps.certifies_common(common, a, b);
}

enum class State : std::uint8_t { Pending, Core, Noncore };

struct Row {
    // First rank beyond the scanned prefix. Zero denotes an empty prefix.
    Id cut = 0;
    std::uint8_t saved = 0;
    State state = State::Pending;
    bool exhausted = false;
    bool spilled = false;
};

struct Window {
    Id begin, end;
};

struct Cursor {
    const Id* next;
    const Id* end;
    Id rank;
    Id witness;
    bool operator<(const Cursor& other) const { return rank > other.rank; }
};

struct Evidence {
    Count largest = 0;
    Count shared = 0;
    Count tables = 0, shared_length = 0;
    bool owns_left = false, owns_right = false;
};

template<OrderedBounds mode>
constexpr bool a4 = mode == OrderedBounds::Shared || mode == OrderedBounds::Duplicate;

template<OrderedBounds mode>
constexpr bool disjoint = mode == OrderedBounds::Disjoint || a4<mode>;

template<Ablation arm>
constexpr bool endpoints = arm!=Ablation::NoEndpoint && arm!=Ablation::Lean && arm!=Ablation::NoOwner;
template<Ablation arm>
constexpr bool owner_upper = arm!=Ablation::NoOwnerUpper && arm!=Ablation::NoOwner;

class OrderedScan {
public:
    OrderedScan(const FactorIndex& index, const SimilarityThreshold& eps, Count mu,
                Count cache_bytes, OrderedStats& stats, const OrderedObserver& observer, Ablation arm)
        : index_(index), eps_(eps), mu_(mu), n_(index.vertex_count()), stats_(stats),
          observer_(observer), order_(n_), rank_(n_), windows_(n_), rows_(n_),
          cache_(index, cache_bytes, true, arm!=Ablation::ForcePrefix, false, true,
                 false, false, false, false, true), arm_(arm) {}

    PscanOnFliResult run(OrderedBounds bounds, MaskMode mask) {
        const auto start = Clock::now();
        prepare_order();
        stats_.order_ms = elapsed(start);
        const auto seed_start = Clock::now();
        seed();
        auto& metrics = result_.stats;
        metrics.block_discovery_ms = elapsed(seed_start);
        if (arm_==Ablation::NoMask || arm_==Ablation::NoBudgetMask || arm_==Ablation::NoOwnerMask)
            mask=MaskMode::Off;
        if (mask!=MaskMode::Off && mu_<=5) {
            if (bounds!=OrderedBounds::Duplicate && bounds!=OrderedBounds::EarlyCut && bounds!=OrderedBounds::Slim)
                throw std::invalid_argument("neighborhood masks require A4-D");
            masks_.build(index_,eps_,order_,mask,stats_.mask);
            use_masks_ = true;
        }

        switch (bounds) {
            case OrderedBounds::None: qualify<OrderedBounds::None>(); break;
            case OrderedBounds::LargestPosting: qualify<OrderedBounds::LargestPosting>(); break;
            case OrderedBounds::Disjoint: qualify<OrderedBounds::Disjoint>(); break;
            case OrderedBounds::Shared: qualify<OrderedBounds::Shared>(); break;
            case OrderedBounds::Duplicate: qualify_duplicate(); break;
            case OrderedBounds::Slim:
                if (!use_masks_ || select_owner_bounds()) {
                    stats_.pilot.enabled=true;
                    qualify<OrderedBounds::Duplicate,false,Ablation::NoEndpoint>();
                } else {
                    qualify<OrderedBounds::Duplicate,false,Ablation::NoOwner>();
                }
                break;
            case OrderedBounds::EarlyCut:
                if (mu_<=5) qualify<OrderedBounds::Duplicate,true>();
                else qualify<OrderedBounds::Duplicate>();
                break;
            default: throw std::invalid_argument("invalid ordered bounds mode");
        }
        metrics.prune_ms = elapsed(start);
        if (arm_==Ablation::NoReuse) {
            // Keep first-owner checks within qualification. Discard their
            // coverage before connection and border recovery.
            for (auto& row : rows_) {
                row.cut=0;
                row.exhausted=false;
            }
        }
        result_.is_core.resize(n_);
        result_.core_cluster.assign(n_, none);
        result_.noncore_clusters.resize(n_);
        for (Id u : order_) {
            result_.is_core[u] = rows_[u].state == State::Core;
            metrics.core_vertices += result_.is_core[u];
        }
        if (metrics.core_vertices) {
            const auto connect_start = Clock::now();
            connect();
            stats_.connection_ms = elapsed(connect_start);
            const auto membership_start = Clock::now();
            memberships();
            stats_.membership_ms = elapsed(membership_start);
        }
#ifdef HINSCAN_A11_AUDIT
        finish_deferred();
#endif
        detail::assign_roles(index_, result_, metrics);
        metrics.core_ms = stats_.connection_ms;
        metrics.noncore_ms = stats_.membership_ms + metrics.role_ms;
        metrics.query_milliseconds = static_cast<Count>(elapsed(start));
        metrics.adaptive_cache = cache_.stats();
        metrics.adaptive_workspace_bytes = cache_.workspace_bytes();
        return std::move(result_);
    }

private:
    bool select_owner_bounds() {
        const auto start=Clock::now();
        auto& probe=stats_.pilot;
        bool use=false;
        {
            OwnerSelection pilot(index_,masks_,probe);
            const auto pending=std::count_if(rows_.begin(),rows_.end(),
                [](const Row& row){ return row.state==State::Pending; });
            const Count samples=std::min<Count>(pending,OwnerSelection::sample_size);
            std::mt19937_64 random(20261227);
            std::vector<Id> sources;
            sources.reserve(samples);
            // Midpoint of each stratum of still-pending sources in degree order.
            Count pos=0;
            for (auto u:order_) {
                if (sources.size()==samples) break;
                if (rows_[u].state!=State::Pending) continue;
                if (pos++==(2*sources.size()+1)*Count(pending)/(2*samples)) sources.push_back(u);
            }
            probe.sources=sources.size();
            // Draw all partners before computing expensive local buckets.
            // A small number of large rows must not consume the entire pilot
            // before high-degree strata have a chance to be sampled.
            for (auto k=sources.size(); k>1; --k)
                std::swap(sources[k-1],sources[random()%k]);
            std::vector<std::pair<Id,Id>> pairs;
            pairs.reserve(samples);
            std::vector<Cursor> heap;
            for (auto u:sources) {
                const auto degree=index_.witnesses(u).size();
                if (degree>probe.limit/2-probe.work) continue;
                probe.work+=degree;
                Id unused_cut=0;
                start_row<OrderedBounds::None,false,Ablation::Full>(u,heap,unused_cut);
                Count copies=0;
                for (const auto& c:heap) copies+=Count(c.end-c.next)-1;
                if (!copies) continue;
                // Sample a compatible non-self posting occurrence. Multiplicity
                // affects this plan choice only, never a vote or a cluster.
                Count ticket=random()%copies;
                for (const auto& c:heap) {
                    const Count count=Count(c.end-c.next)-1;
                    if (ticket>=count) { ticket-=count; continue; }
                    const auto v=c.next[ticket+(rank_[c.next[ticket]]>=rank_[u])];
                    pairs.emplace_back(u,v);
                    break;
                }
            }
            for (const auto& [u,v]:pairs) {
                const auto a=index_.degree(u), b=index_.degree(v);
                auto t=eps_.required_common_neighbors(a,b);
                while (!enough(eps_,t,a,b)) ++t;
                while (t && enough(eps_,t-1,a,b)) --t;
                pilot.inspect(u,v,t);
            }
            use=pilot.enable();
        }
        probe.ms=elapsed(start);
        return use;
    }

    void qualify_duplicate() {
        // Select the inner loop once per query. Do not test ablation flags
        // on each posting or keep arrays for disabled proof families.
        constexpr auto d=OrderedBounds::Duplicate;
        switch (arm_) {
            case Ablation::NoEndpoint: return qualify<d,false,Ablation::NoEndpoint>();
            case Ablation::NoContainment: return qualify<d,false,Ablation::NoContainment>();
            case Ablation::Lean: return qualify<d,false,Ablation::Lean>();
            case Ablation::NoOwnerUpper: return qualify<d,false,Ablation::NoOwnerUpper>();
            case Ablation::NoOwnerMask:
            case Ablation::NoOwner: return qualify<d,false,Ablation::NoOwner>();
            case Ablation::NoLargest: return qualify<d,false,Ablation::NoLargest>();
            case Ablation::NoBudgetMask:
            case Ablation::NoBudget: return qualify<OrderedBounds::Shared>();
            case Ablation::NoBudgetShared:
                return qualify<OrderedBounds::Shared,false,Ablation::NoBudgetShared>();
            case Ablation::NoReuse: return qualify<d,false,Ablation::NoReuse>();
            default: return qualify<d>();
        }
    }

    void prepare_order() {
        std::iota(order_.begin(), order_.end(), Id{0});
        std::sort(order_.begin(), order_.end(), [&](Id i, Id j) {
            const auto a = index_.degree(i), b = index_.degree(j);
            return a != b ? a < b : i < j;
        });
        // In degree order both ends of the compatible interval are monotone.
        Id lo = 0, hi = 0;
        for (Id r = 0; r < n_; ++r) {
            const auto u = order_[r];
            rank_[u] = r;
            const auto d = index_.degree(u);
            while (lo < r) {
                const auto a = index_.degree(order_[lo]);
                if (enough(eps_, a, a, d)) break;
                ++lo;
            }
            while (hi < n_ && enough(eps_, d, d, index_.degree(order_[hi]))) ++hi;
            windows_[u] = {lo,hi};
        }
        stats_.capacity = arm_==Ablation::NoReuse ? 0 : std::min<Count>(4, mu_-1);
        positives_.resize(n_*stats_.capacity);
        stats_.positive_bytes = positives_.capacity()*sizeof(Id);
        stats_.boundary_bytes = rows_.capacity()*sizeof(Row);
        stats_.order_bytes = (order_.capacity()+rank_.capacity())*sizeof(Id) +
                             windows_.capacity()*sizeof(Window);
    }

    void seed() {
        if (arm_!=Ablation::NoSeed) seed_postings();
        for (Id u : order_) {
            if (index_.degree(u) < mu_) rows_[u].state = State::Noncore;
        }
    }

    void seed_postings() {
        auto& metrics = result_.stats;
        for (Id w = 0; w < index_.center_count(); ++w) {
            const auto& posting = index_.degree_ordered_posting(w);
            const auto end = detail::connected_prefix_end(index_, eps_, posting, mu_-1);
            if (end == posting.begin()) continue;
            ++metrics.certified_blocks;
            metrics.block_incidences += end - posting.begin();
            for (auto it = posting.begin(); it != end; ++it) {
                if (rows_[*it].state != State::Core) {
                    rows_[*it].state = State::Core;
                    ++metrics.block_core_vertices;
                }
            }
        }
    }

    template<OrderedBounds bounds,Ablation arm>
    void prepare_disjoint() {
        const auto start = Clock::now();
        if constexpr (arm!=Ablation::NoOwner) bucket_.resize(index_.center_count());
        if constexpr (owner_upper<arm>) residual_.resize(n_);
        if constexpr (a4<bounds>) {
            if constexpr (endpoints<arm>) owners_.resize(n_);
            if constexpr (arm!=Ablation::NoBudgetShared) source_tags_.assign(index_.center_count(),none);
        }
        if constexpr (bounds == OrderedBounds::Duplicate) lengths_.resize(n_);
        // A vertex belongs to its longest posting, breaking ties by witness ID.
        // Thus bucket counts can be added even if the postings themselves overlap.
        if constexpr (arm!=Ablation::NoOwner) for (Id u = 0; u < n_; ++u) {
            Id owner = none;
            Count largest = 0;
            for (Id w : index_.witnesses(u)) {
                const auto size = index_.posting(w).size();
                if (size > largest || (size == largest && w < owner)) {
                    owner = w;
                    largest = size;
                }
            }
            if (owner != none) ++bucket_[owner];
            if constexpr (a4<bounds> && endpoints<arm>) owners_[u] = owner;
        }
        for (Id u = 0; u < n_; ++u) {
            Count covered = 0;
            for (Id w : index_.witnesses(u)) {
                if constexpr (owner_upper<arm>) covered += bucket_[w];
                if constexpr (bounds == OrderedBounds::Duplicate)
                    lengths_[u] += index_.posting(w).size();
            }
            if constexpr (owner_upper<arm>) {
                if (covered > index_.degree(u))
                    throw std::logic_error("disjoint cover exceeds closed degree");
                residual_[u] = static_cast<Id>(index_.degree(u)-covered);
            }
        }
        stats_.summary_bytes = (bucket_.capacity() + residual_.capacity() +
            owners_.capacity() + source_tags_.capacity()) * sizeof(Id) + lengths_.capacity()*sizeof(Count);
        stats_.summary_ms = elapsed(start);
    }

    template<OrderedBounds bounds = OrderedBounds::None,Ablation arm=Ablation::Full>
    bool decide(Id u, Id v, OrderedPhase phase, Evidence evidence = {}) {
        if (phase == OrderedPhase::Qualification) ++stats_.qualify_checks;
        else if (phase == OrderedPhase::Connection) ++stats_.connect_checks;
        else ++stats_.border_checks;
        const auto a = index_.degree(u), b = index_.degree(v);
        auto required = eps_.required_common_neighbors(a,b);
        // Correct rounding at integer boundaries with the exact predicate.
        while (!enough(eps_, required, a, b)) ++required;
        while (required > 0 && enough(eps_, required-1, a, b)) --required;
        bool similar = true;
        bool need_predicate = required > 2;
        if constexpr (bounds != OrderedBounds::None && arm!=Ablation::NoLargest) {
            if (need_predicate && evidence.largest >= required) {
                ++stats_.posting_accepts;
                need_predicate = false;
            }
        }
        if constexpr (disjoint<bounds> && arm!=Ablation::NoOwner) {
            // Every common neighbor outside the shared buckets is uncovered
            // on at least one side. Equality of the upper bound is inconclusive.
            if (need_predicate && evidence.shared >= required) {
                ++stats_.disjoint_accepts;
                need_predicate = false;
            } else if (owner_upper<arm> && need_predicate &&
                       evidence.shared + residual_[u] + residual_[v] < required) {
                ++stats_.disjoint_rejects;
                need_predicate = false;
                similar = false;
            }
        }
        QualificationEvidence proof{source_tags_,u,bounds == OrderedBounds::Duplicate};
        if constexpr (a4<bounds>) {
            if (need_predicate) {
                const Count k = index_.witnesses(v).size();
                if (endpoints<arm> && evidence.shared + !evidence.owns_left + !evidence.owns_right >= required) {
                    ++stats_.endpoint_accepts;
                    need_predicate = false;
                } else if (arm!=Ablation::NoContainment && arm!=Ablation::Lean &&
                           (evidence.tables == k || evidence.tables == index_.witnesses(u).size())) {
                    // The degree window already guarantees min(a,b) >= required.
                    ++stats_.containment_accepts;
                    need_predicate = false;
                } else if constexpr (bounds == OrderedBounds::Duplicate) {
                    // Duplicates of v and u are hits. Shared postings cannot miss.
                    proof.slack = lengths_[v] - b - (k-1) - (evidence.tables-1);
                    proof.max_missing = lengths_[v] - evidence.shared_length - (k-evidence.tables);
                    if (proof.max_missing <= b-required) {
                        ++stats_.initial_accepts;
                        need_predicate = false;
                    }
                }
            }
        }
        // Before activation so a rejected pair need not construct either row.
        // Only qualification has merged every common posting.
#ifdef HINSCAN_A10_AUDIT
        bool tracked=false;
#endif
        if (need_predicate && use_masks_) {
            auto& m = stats_.mask;
            const Count copies = phase==OrderedPhase::Qualification ? evidence.tables : 1;
            const auto upper=masks_.upper(u,v,a,b,copies,m);
            if (upper<required) {
                ++m.rejects;
                if (phase==OrderedPhase::Qualification) ++m.qualify_rejects;
                else if (phase==OrderedPhase::Connection) ++m.connect_rejects;
                else ++m.border_rejects;
                similar = need_predicate = false;
            }
#ifdef HINSCAN_A10_AUDIT
            else if (phase==OrderedPhase::Qualification) {
                tracked=true;
                need_predicate=!ProbeAudit::current->filter(u,v,required,evidence.largest,
                                                            upper,source_tags_,similar);
            }
#endif
        }
        if (need_predicate) {
#ifdef HINSCAN_A11_AUDIT
            auto& audit=*DeferredAudit::current;
            if (phase==OrderedPhase::Qualification && audit.allow) {
                if ((audit.mode==DeferredAudit::All || audit.mode==DeferredAudit::Noncore)
                    && active_!=u) {
                    cache_.activate(u);
                    active_=u;
                }
                audit.push(v,required,proof);
                return false; // caller checks held before committing any vote
            }
#endif
            if (phase == OrderedPhase::Qualification) ++stats_.qualify_predicates;
            if (active_ != u) {
                cache_.activate(u);
                active_ = u;
            }
            ++result_.stats.exact_similarity_checks;
            if constexpr (a4<bounds> && arm!=Ablation::NoBudgetShared)
                similar = cache_.check_qualified(v, required, proof);
            else similar = cache_.check(v, required);
#ifdef HINSCAN_A11_AUDIT
            audit.record(u,v,phase,similar,cache_.stats());
#endif
        }
#ifdef HINSCAN_A10_AUDIT
        if (tracked) ProbeAudit::current->record(u,v,similar,cache_.stats());
#endif
        if (observer_) {
#ifdef HINSCAN_A8_AUDIT
            const auto& data=cache_.stats();
            stats_.observed_prefix=data.witness_entries_read;
            stats_.observed_stream=data.streaming_posting_entries;
            stats_.observed_full=data.list_checks+data.bitmap_checks+data.streaming_checks;
            stats_.observed_units=data.intersection_units;
            stats_.observed_mask=stats_.mask.tests;
            stats_.observed_cache=result_.stats.exact_similarity_checks;
            stats_.observed_required=required;
#endif
            observer_(u,v,phase,similar);
        }
        return similar;
    }

    void save_positive(Id u, Id v) {
        auto& row = rows_[u];
        if (row.spilled) return;
        if (row.saved == stats_.capacity) {
            row.spilled = true;
            ++stats_.spilled_rows;
            stats_.saved -= row.saved;
            row.saved = 0;
            return;
        }
        positives_[u*stats_.capacity + row.saved++] = v;
        ++stats_.saved;
        stats_.peak_saved = std::max(stats_.peak_saved, stats_.saved);
    }

    template<class Visit>
    void for_saved(Visit visit) const {
        for (Id u : order_) {
            for (unsigned i = 0; i < rows_[u].saved; ++i)
                visit(u, positives_[u*stats_.capacity+i]);
        }
    }

    // Incoming decisions already updated both endpoints. For a fixed source
    // this predicate is identical on every copy of the same candidate, so
    // no surviving pair loses any of its common-witness evidence.
    void advance_incoming(Cursor& entry, Id source_rank, Id& furthest) {
        while (entry.next!=entry.end) {
            const Id v=*entry.next;
            const Id r=rank_[v];
            if (r>=source_rank) break;
            ++stats_.early_probes;
            if (rows_[v].cut<=source_rank) break;
            ++stats_.early_skips;
            furthest=std::max(furthest,Id(r+1));
            ++entry.next;
        }
    }

    // The FLI lists original IDs in the same (closed degree, ID) order as rank_.
    template<OrderedBounds bounds,bool early,Ablation arm>
    void start_row(Id u, std::vector<Cursor>& heap, Id& furthest) {
        heap.clear();
        const auto range = windows_[u];
        const auto by_rank = [&](Id vertex, Id r) { return rank_[vertex] < r; };
        for (auto w : index_.witnesses(u)) {
            // Each original source starts at most once during qualification.
            if constexpr (a4<bounds> && arm!=Ablation::NoBudgetShared) source_tags_[w] = u;
            const auto& list = index_.degree_ordered_posting(w);
            const auto first = std::lower_bound(list.begin(), list.end(), range.begin, by_rank);
            const auto last = std::lower_bound(first, list.end(), range.end, by_rank);
            if (first != last) {
                Cursor entry{&*first,list.data()+(last-list.begin()),0,w};
                if constexpr (early) advance_incoming(entry,rank_[u],furthest);
                if (entry.next==entry.end) continue;
                entry.rank=rank_[*entry.next];
                heap.push_back(entry);
            }
        }
        std::make_heap(heap.begin(), heap.end());
    }

    template<OrderedBounds bounds,bool early,Ablation arm>
    Id pop_candidate(Id u, std::vector<Cursor>& heap, Evidence& evidence, Id& furthest) {
        const auto r = heap.front().rank;
        do {
            std::pop_heap(heap.begin(), heap.end());
            auto& entry = heap.back();
            if constexpr (bounds != OrderedBounds::None) {
                // Use the full posting, not the degree-compatible slice.
                const Count size = index_.posting(entry.witness).size();
                if constexpr (arm!=Ablation::NoLargest) evidence.largest = std::max(evidence.largest, size);
                if constexpr (bounds == OrderedBounds::Duplicate) evidence.shared_length += size;
            }
            if constexpr (a4<bounds>) {
                ++evidence.tables;
                if constexpr (endpoints<arm>) {
                    evidence.owns_left |= entry.witness == owners_[u];
                    evidence.owns_right |= entry.witness == owners_[order_[r]];
                }
            }
            if constexpr (disjoint<bounds> && arm!=Ablation::NoOwner)
                evidence.shared += bucket_[entry.witness];
            ++result_.stats.degree_bucket_posting_entries_read;
            ++entry.next;
            if constexpr (early) advance_incoming(entry,rank_[u],furthest);
            if (entry.next == entry.end) {
                heap.pop_back();
            } else {
                entry.rank = rank_[*entry.next];
                std::push_heap(heap.begin(), heap.end());
            }
        } while (!heap.empty() && heap.front().rank == r);
        return order_[r];
    }

    template<OrderedBounds bounds,bool early=false,Ablation arm=Ablation::Full>
    void qualify() {
#ifdef HINSCAN_A11_AUDIT
        auto& audit=*DeferredAudit::current;
        audit.check(mu_==5 && arm==Ablation::NoEndpoint && !early,"unsupported A11 schedule");
#endif
        if constexpr (disjoint<bounds>) prepare_disjoint<bounds,arm>();
        const auto start = Clock::now();
        std::vector<Id> lower(n_,1), upper(n_);
        for (Id u : order_) upper[u] = static_cast<Id>(index_.degree(u));
        auto update = [&](Id u, bool similar) {
            if (rows_[u].state != State::Pending) return;
            if (similar) ++lower[u];
            else --upper[u];
            if (lower[u] >= mu_) rows_[u].state = State::Core;
            else if (upper[u] < mu_) rows_[u].state = State::Noncore;
        };
        std::vector<Cursor> heap;
        for (Id u : order_) {
            auto& row = rows_[u];
            if (row.state != State::Pending) continue;
            Id furthest=0;
            start_row<bounds,early,arm>(u,heap,furthest);
            Count owned = 0;
            while (!heap.empty() && row.state == State::Pending) {
                Evidence evidence;
                const Id v = pop_candidate<bounds,early,arm>(u,heap,evidence,furthest);
                if (u == v) continue;
                ++stats_.qualify_candidates;
                row.cut = rank_[v]+1;
                if constexpr (!early) {
                    if (rank_[u] < rows_[v].cut
#ifdef HINSCAN_A11_AUDIT
                        && !audit.take(v,u) // unvoted exception changes owner
#endif
                    ) {
                        // Earlier owner already updated u, even if its buffer spilled.
                        ++stats_.incoming;
                        continue;
                    }
                }
                ++owned;
#ifdef HINSCAN_A11_AUDIT
                audit.begin(rows_[v].state==State::Core,rows_[v].state==State::Noncore,lower[u]);
#endif
                const bool similar = decide<bounds,arm>(u,v,OrderedPhase::Qualification,evidence);
#ifdef HINSCAN_A11_AUDIT
                if (audit.held) continue;
#endif
                if constexpr (arm!=Ablation::NoReuse) {
                    if (similar) save_positive(u,v);
                }
                update(u,similar);
                update(v,similar);
#ifdef HINSCAN_A11_AUDIT
                // Release while a held vote could be decisive. The saved
                // budget is still valid for this source and its witness tags.
                while (audit.top && row.state==State::Pending && lower[u]+audit.top>=mu_) {
                    const auto ticket=audit.stack[--audit.top];
                    ++audit.released;
                    if (active_!=u) {
                        cache_.activate(u);
                        active_=u;
                    }
                    QualificationEvidence proof{source_tags_,u,true,ticket.slack,ticket.max_missing};
                    ++stats_.qualify_predicates;
                    ++result_.stats.exact_similarity_checks;
                    const bool yes=cache_.check_qualified(ticket.v,ticket.required,proof);
                    audit.record(u,ticket.v,OrderedPhase::Qualification,yes,cache_.stats());
                    if (observer_) observer_(u,ticket.v,OrderedPhase::Qualification,yes);
                    if (yes) save_positive(u,ticket.v);
                    update(u,yes);
                    update(ticket.v,yes);
                }
#endif
            }
            if (row.spilled) stats_.spill_owned_pairs += owned;
            if (heap.empty()) {
                // A cursor can look past the final decision. Credit a trailing
                // run only if the unfiltered row would also have drained it.
                if constexpr (early) {
                    if (row.state==State::Pending) row.cut=std::max(row.cut,furthest);
                    row.exhausted=furthest<=row.cut;
                } else row.exhausted = true;
                if (row.state == State::Pending) row.state = State::Noncore;
            }
#ifdef HINSCAN_A11_AUDIT
            if (audit.top) {
                audit.check(row.state==State::Noncore && lower[u]+audit.top<mu_,
                            "undecided core or invalid residual capacity");
                unsigned out=0;
                for (unsigned k=0;k<audit.top;++k) {
                    Id v=audit.stack[k].v;
                    if (rows_[v].state==State::Noncore) ++audit.discard_nn;
                    else {
                        audit.exceptions[u][out++]=v;
                        ++audit.retained;
                    }
                }
                audit.left_rows+=out!=0;
                audit.top=0;
            }
#endif
        }
        stats_.qualification_ms = elapsed(start);
        const auto& c = cache_.stats();
#ifdef HINSCAN_A11_AUDIT
        audit.close_qualification(c);
#endif
        stats_.qualify_prefix_checks = c.witness_bound_checks;
        stats_.qualify_prefix_reads = c.witness_entries_read;
        stats_.qualify_full_checks = c.list_checks + c.bitmap_checks + c.streaming_checks;
        if constexpr (disjoint<bounds>) {
            std::vector<Id>().swap(bucket_);
            std::vector<Id>().swap(residual_);
            std::vector<Id>().swap(owners_);
            std::vector<Id>().swap(source_tags_);
            std::vector<Count>().swap(lengths_);
        }
    }

    // When both cuts cover the pair, only the earlier source owned its
    // decision. A spilled owner cannot transfer storage to the later row.
    bool covered(Id u, Id v, OrderedPhase phase) {
        if (rank_[u] > rank_[v]) std::swap(u,v);
        const Row* owner = nullptr;
        if (rank_[v] < rows_[u].cut) owner = &rows_[u];
        else if (rank_[u] < rows_[v].cut) owner = &rows_[v];
        if (!owner) return false;
        if (!owner->spilled) {
            ++stats_.covered;
            return true;
        }
        ++stats_.rechecks;
        if (phase == OrderedPhase::Connection) ++stats_.connect_rechecks;
        else ++stats_.border_rechecks;
        return false;
    }

    void build_core_view(detail::DisjointSet& sets) {
        // Flat, stable filter of the postings. Only candidates are restricted:
        // all degrees, posting masses and similarity checks use the full FLI.
        const auto m = index_.center_count();
        offsets_.resize(m+1);
        star_end_.resize(m);
        Count incidences = 0;
        for (Id u : order_) {
            if (result_.is_core[u]) incidences += index_.witnesses(u).size();
        }
        core_ranks_.reserve(incidences);
        for (Id w = 0; w < m; ++w) {
            const auto& list = index_.degree_ordered_posting(w);
            const auto begin = core_ranks_.size();
            for (Id v : list) {
                if (result_.is_core[v]) core_ranks_.push_back(rank_[v]);
            }
            offsets_[w+1] = core_ranks_.size();
            if (core_ranks_.size() == begin || arm_==Ablation::NoStar) continue;
            const Id first = order_[core_ranks_[begin]];
            auto end = begin+1;
            for (; end < core_ranks_.size(); ++end) {
                const Id v = order_[core_ranks_[end]];
                if (!enough(eps_,list.size(),index_.degree(first),index_.degree(v))) break;
                sets.unite(first,v);
            }
            star_end_[w] = end;
        }
        stats_.core_view_bytes = core_ranks_.capacity()*sizeof(Id) +
            (offsets_.capacity()+star_end_.capacity())*sizeof(std::size_t);
    }

    template<class Visit>
    void scan_cores(Id u, OrderedPhase phase, std::vector<Id>& seen, Visit visit) {
        const bool connecting = phase == OrderedPhase::Connection;
        const auto window = windows_[u];
        // Orient core pairs before measuring the savings from the star and cut.
        const Id first_rank = connecting ? rank_[u]+1 : window.begin;
        if (first_rank >= window.end) return;
        const bool can_cut = connecting ? !rows_[u].spilled : stats_.spilled_rows == 0;
        const Id cut = can_cut ? std::min(rows_[u].cut, window.end) : 0;

        for (Id w : index_.witnesses(u)) {
            const auto first = core_ranks_.begin()+offsets_[w];
            const auto last = core_ranks_.begin()+offsets_[w+1];
            if (first == last) continue;
            auto begin = std::lower_bound(first,last,first_rank);
            // For oriented core pairs, if the larger endpoint is in this
            // certified star then both endpoints are already connected.
            if (connecting) {
                const auto star = core_ranks_.begin()+star_end_[w];
                if (begin < star) {
                    // The star's pairs satisfy the degree ratio by construction.
                    result_.stats.block_prefix_entries_skipped += star-begin;
                    begin = star;
                }
            }
            if (cut > first_rank) {
                const auto after = std::lower_bound(begin,last,cut);
                stats_.cut_skipped += after-begin;
                begin = after;
            }
            for (auto it = begin; it != last && *it < window.end; ++it) {
                ++result_.stats.degree_bucket_posting_entries_read;
                const Id v = order_[*it];
                if (seen[v] == u) continue;
                seen[v] = u;
                if (connecting) ++stats_.connect_candidates;
                else ++stats_.border_candidates;
                visit(v);
            }
        }
    }

    void connect() {
        detail::DisjointSet sets(n_);
        for_saved([&](Id u, Id v) {
            if (result_.is_core[u] && result_.is_core[v]) sets.unite(u,v);
        });
        build_core_view(sets);
        std::vector<Id> seen(n_,none);
        for (Id u : order_) {
            if (!result_.is_core[u]) continue;
            scan_cores(u,OrderedPhase::Connection,seen,[&](Id v) {
                if (sets.find(u) == sets.find(v)) {
                    ++stats_.same_component;
                    return;
                }
                if (!covered(u,v,OrderedPhase::Connection) && decide(u,v,OrderedPhase::Connection))
                    sets.unite(u,v);
            });
        }
        // Iterating original IDs in ascending order fixes the output label.
        std::vector<Id> minimum(n_,none);
        for (Id u = 0; u < n_; ++u) {
            if (!result_.is_core[u]) continue;
            auto& label = minimum[sets.find(u)];
            if (label == none) {
                label = u;
                ++result_.stats.clusters;
            }
            result_.core_cluster[u] = label;
        }
    }

    void memberships() {
        auto add = [&](Id u, Id v) { result_.noncore_clusters[u].push_back(result_.core_cluster[v]); };
        for_saved([&](Id u, Id v) {
            if (result_.is_core[u] != result_.is_core[v]) {
                if (result_.is_core[u]) add(v,u);
                else add(u,v);
            }
        });
        std::vector<Id> seen(n_,none);
        std::vector<Id> assigned(n_,none);
        for (Id u : order_) {
            if (result_.is_core[u] || (!stats_.spilled_rows && rows_[u].exhausted)) continue;
            for (Id label : result_.noncore_clusters[u]) assigned[label] = u;
            scan_cores(u,OrderedPhase::Border,seen,[&](Id v) {
                // Deduplicate output storage only. V2 still evaluates all uncovered pairs.
                if (covered(u,v,OrderedPhase::Border) || !decide(u,v,OrderedPhase::Border)) return;
                const Id label = result_.core_cluster[v];
                if (assigned[label] == u) return;
                assigned[label] = u;
                add(u,v);
            });
        }
    }

#ifdef HINSCAN_A11_AUDIT
    void finish_deferred() {
        auto& audit=*DeferredAudit::current;
        if (audit.mode==DeferredAudit::Fixed) return;
        // An exhausted noncore can still have untested core neighbors.
        for (Id u:order_) {
            auto& groups=result_.noncore_clusters[u];
            for (Id v:audit.exceptions[u]) {
                if (v==DeferredAudit::empty) continue;
                audit.check(!result_.is_core[u],"deferred owner is core");
                if (!result_.is_core[v]) {++audit.late_nn; continue;}
                const Id label=result_.core_cluster[v];
                if (std::find(groups.begin(),groups.end(),label)!=groups.end()) {
                    ++audit.same_label;
                    continue;
                }
                ++audit.late_check;
                const auto before=result_.stats.exact_similarity_checks;
                if (decide(u,v,OrderedPhase::Border)) {
                    groups.push_back(label);
                    ++audit.late_yes;
                }
                audit.late_backend+=result_.stats.exact_similarity_checks-before;
            }
        }
    }
#endif

    const FactorIndex& index_;
    const SimilarityThreshold& eps_;
    Count mu_;
    std::size_t n_;
    OrderedStats& stats_;
    const OrderedObserver& observer_;
    std::vector<Id> order_, rank_, positives_, core_ranks_;
    std::vector<Id> bucket_, residual_, owners_, source_tags_;
    std::vector<Count> lengths_;
    std::vector<Window> windows_;
    std::vector<Row> rows_;
    std::vector<std::size_t> offsets_, star_end_;
    ExactNeighborhoodCache cache_;
    const Ablation arm_;
    NeighborhoodMask masks_;
    bool use_masks_ = false;
    Id active_ = none;
    PscanOnFliResult result_;
};
} // namespace

PscanOnFliResult run_ordered_scan(const FactorIndex& index, const SimilarityThreshold& threshold,
                                  Count mu, Count cache_bytes, OrderedStats& stats,
                                  const OrderedObserver& observe, OrderedBounds bounds, MaskMode mask,
                                  Ablation arm) {
    if (arm!=Ablation::Full && (mu!=5 || bounds!=OrderedBounds::Duplicate || mask!=MaskMode::Fixed1024))
        throw std::invalid_argument("component experiments require A5-1024 and mu=5");
    pscan_mu_from_hinscan(mu);
    if (!threshold.numerator || threshold.numerator > threshold.denominator)
        throw std::invalid_argument("V2 requires epsilon in (0,1]");
    stats = {};
    if (mu > index.vertex_count()) {
        PscanOnFliResult empty;
        empty.is_core.resize(index.vertex_count(), false);
        empty.core_cluster.assign(index.vertex_count(), none);
        empty.noncore_clusters.resize(index.vertex_count());
        empty.roles.assign(index.vertex_count(), PscanVertexRole::Outlier);
        empty.stats.outlier_vertices = index.vertex_count();
        return empty;
    }
    auto result = OrderedScan(index,threshold,mu,cache_bytes,stats,observe,arm).run(bounds,mask);
    result.stats.candidate_vertices_emitted = stats.qualify_candidates +
        stats.connect_candidates + stats.border_candidates;
    return result;
}

} // namespace hinscan
