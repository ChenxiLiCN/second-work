#include "scan/ExactNeighborhoodCache.h"
#ifdef HINSCAN_A12_AUDIT
#include "scan/PressureAudit.h"
#endif
#ifdef HINSCAN_A9_AUDIT
#include "scan/OverlapAudit.h"
#endif
#include "scan/QueryProfile.h"
#include <algorithm>
#include <chrono>
#include <stdexcept>
#include <numeric>
#if defined(_MSC_VER)
#include <intrin.h>
#endif

namespace hinscan {
namespace {
unsigned popcount(std::uint64_t x) {
    // Portable SWAR; compilers targeting POPCNT recognize this expression.
    x -= (x >> 1) & 0x5555555555555555ULL;
    x = (x & 0x3333333333333333ULL) + ((x >> 2) & 0x3333333333333333ULL);
    return static_cast<unsigned>((((x + (x >> 4)) & 0x0f0f0f0f0f0f0f0fULL) *
                                  0x0101010101010101ULL) >> 56);
}
unsigned lowest_bit(std::uint64_t x) {
#if defined(_MSC_VER)
    unsigned long bit;
    _BitScanForward64(&bit, x);
    return bit;
#else
    return static_cast<unsigned>(__builtin_ctzll(x));
#endif
}

using BitmapCounter = std::uint64_t (*)(const std::uint64_t*, const std::uint64_t*,
                                      const VertexId*, std::size_t);
std::uint64_t portable_count(const std::uint64_t* active, const std::uint64_t* row,
                             const VertexId* ids, std::size_t count) {
    std::uint64_t common = 0;
    if (ids) {
        for (std::size_t i = 0; i < count; ++i) common += popcount(active[ids[i]] & row[i]);
    } else {
        for (std::size_t i = 0; i < count; ++i) common += popcount(active[i] & row[i]);
    }
    return common;
}
#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
__attribute__((target("popcnt")))
std::uint64_t hardware_count(const std::uint64_t* active, const std::uint64_t* row,
                             const VertexId* ids, std::size_t count) {
    std::uint64_t common = 0;
    if (ids) {
        for (std::size_t i = 0; i < count; ++i)
            common += __builtin_popcountll(active[ids[i]] & row[i]);
    } else {
        for (std::size_t i = 0; i < count; ++i)
            common += __builtin_popcountll(active[i] & row[i]);
    }
    return common;
}
#endif
BitmapCounter bitmap_counter() {
#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
    return __builtin_cpu_supports("popcnt") ? hardware_count : portable_count;
#else
    return portable_count;
#endif
}
}

ExactNeighborhoodCache::ExactNeighborhoodCache(const FactorIndex& index,
                                               std::uint64_t byte_budget,
                                               bool witness_bounds, bool pressure_only,
                                               bool witness_bitmaps, bool witness_exclusion,
                                               bool single_pass, bool lean_workspaces, bool resumable,
                                               bool reverse_witness_counts, bool witness_prefix,
                                               bool witness_reuse)
    : index_(index), budget_(byte_budget), rows_(index.vertex_count()),
      previous_(index.vertex_count(), missing), next_(index.vertex_count(), missing),
      scratch_((index.vertex_count() + 63) / 64, 0), active_(scratch_.size(), 0) {
    const auto start = std::chrono::steady_clock::now();
    single_pass_ = single_pass;
    resumable_=resumable;
    if (resumable_ && (!single_pass || !lean_workspaces))
        throw std::invalid_argument("resumable cache requires single-pass lean execution");
#ifdef HINSCAN_HOTSPOTS
    stats_.hotspots=std::make_shared<HotspotTrace>(index.vertex_count());
#endif
    lean_workspaces_ = lean_workspaces;
    witness_bounds_ = witness_bounds && !single_pass_;
    pressure_only_ = pressure_only;
    witness_exclusion_ = witness_exclusion;
    reverse_witness_counts_ = reverse_witness_counts;
    if (reverse_witness_counts_ && (!witness_bounds_ || witness_bitmaps))
        throw std::invalid_argument("reverse witness counts require list-based witness bounds");
    if (witness_prefix) {
        if (!witness_bounds_ || !witness_exclusion_ || witness_bitmaps || reverse_witness_counts_)
            throw std::invalid_argument("witness prefix requires list-based exclusion");
        witness_prefix_offsets_.resize(index.center_count());
    }
    if (witness_reuse) {
        if (!witness_prefix)
            throw std::invalid_argument("witness reuse requires witness prefix counting");
        witness_reuse_anchors_.assign(index.vertex_count(), missing);
    }
    if (witness_bitmaps) {
        witness_rows_.resize(index.center_count());
        witness_prepared_.resize(index.center_count(), false);
        witness_bitmap_budget_ = byte_budget;
    }
    if (witness_bounds_) {
        witness_counts_.resize(index.center_count());
        witness_epochs_.resize(index.center_count(), 0);
    }
    // A direct-mapped table uses at most 1/16 of the SAME cache budget, capped
    // at 65536 records. Collisions evict a record, never approximate equality.
    std::size_t bound_slots = 0;
    if (sizeof(PairBound) <= byte_budget / 16) {
        bound_slots = 1;
        while (bound_slots < 65536 && 2 * bound_slots * sizeof(PairBound) <= byte_budget / 16)
            bound_slots *= 2;
    }
    pair_bounds_.resize(bound_slots);
    stats_.pair_bound_bytes = pair_bounds_.capacity() * sizeof(PairBound);
    budget_ -= stats_.pair_bound_bytes;
    canonical_.resize(index.vertex_count());
    std::iota(canonical_.begin(), canonical_.end(), VertexId{0});
    std::vector<std::pair<std::uint64_t, VertexId>> signatures;
    signatures.reserve(index.vertex_count());
    for (VertexId v = 0; v < index.vertex_count(); ++v) {
        const auto& witnesses = index.witnesses(v);
        if (witnesses.empty()) {
            ++stats_.distinct_factor_rows; // Each isolated vertex has its own {v}.
            continue;
        }
        if (witness_reuse) {
            std::size_t largest = 0;
            for (const auto w : witnesses) {
                const auto size = index.posting(w).size();
                if (size > largest) {
                    largest = size;
                    witness_reuse_anchors_[v] = w;
                }
            }
        }
        std::uint64_t hash = 14695981039346656037ULL;
        for (const auto w : witnesses) { hash ^= w; hash *= 1099511628211ULL; }
        signatures.emplace_back(hash, v);
    }
    std::sort(signatures.begin(), signatures.end(), [&](const auto& a, const auto& b) {
        if (a.first != b.first) return a.first < b.first;
        return index.witnesses(a.second) < index.witnesses(b.second);
    });
    VertexId representative = missing;
    std::uint64_t previous_hash = 0;
    for (const auto& entry : signatures) {
        const auto v = entry.second;
        // Hashes only group candidates. Equality is checked on the full sorted
        // witness lists; collisions cannot merge different neighborhoods.
        if (representative == missing || previous_hash != entry.first ||
            index.witnesses(representative) != index.witnesses(v)) {
            representative = v;
            previous_hash = entry.first;
            ++stats_.distinct_factor_rows;
        }
        canonical_[v] = representative;
        if (index.degree(v) != index.degree(representative))
            throw std::logic_error("equal factors have unequal closed degrees");
    }
    // A nonempty witness posting includes every vertex carrying that witness,
    // so equal witness lists imply equal CLOSED neighborhoods, including self.
    stats_.factor_sharing_ms = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - start).count();
}

void ExactNeighborhoodCache::unlink(VertexId v) {
    if (previous_[v] != missing) next_[previous_[v]] = next_[v];
    else head_ = next_[v];
    if (next_[v] != missing) previous_[next_[v]] = previous_[v];
    else tail_ = previous_[v];
    previous_[v] = next_[v] = missing;
}

void ExactNeighborhoodCache::touch(VertexId v) {
    if (head_ == v) return;
    if (previous_[v] != missing || next_[v] != missing || tail_ == v) unlink(v);
    next_[v] = head_;
    if (head_ != missing) previous_[head_] = v;
    else tail_ = v;
    head_ = v;
}

std::unique_ptr<ExactNeighborhoodCache::Row>
ExactNeighborhoodCache::generate(VertexId vertex) {
    const auto start = std::chrono::steady_clock::now();
#ifdef HINSCAN_HOTSPOTS
    const auto before_entries=stats_.posting_entries;
#endif
    for (const auto word : touched_) scratch_[word] = 0;
    touched_.clear();
    auto visit = [&](VertexId candidate) {
        const auto word = candidate >> 6U;
        if (scratch_[word] == 0) touched_.push_back(word);
        scratch_[word] |= std::uint64_t{1} << (candidate & 63U);
    };
    visit(vertex);
    for (const auto witness : index_.witnesses(vertex)) {
        const auto& posting = index_.posting(witness);
        stats_.posting_entries += posting.size();
        for (const auto candidate : posting) visit(candidate);
    }
    auto row = encode_scratch(vertex);
    const auto elapsed=std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - start).count();
    stats_.generation_ms+=elapsed;
#ifdef HINSCAN_HOTSPOTS
    auto& work=stats_.hotspots->rows[vertex];
    ++work.generation_calls;
    work.generation_entries+=stats_.posting_entries-before_entries;
    work.generation_ms+=elapsed;
#endif
    return row;
}

std::unique_ptr<ExactNeighborhoodCache::Row>
ExactNeighborhoodCache::encode_scratch(VertexId vertex,std::uint64_t known,const ResumeCursor* cursor) {
    auto row = std::make_unique<Row>();
    row->degree = known==~std::uint64_t{0}?index_.degree(vertex):known;
    const std::size_t suffix=cursor?3:0;
    const auto list_bytes = row->degree * sizeof(VertexId);
    const auto sparse_bytes = touched_.size() * (sizeof(VertexId) + sizeof(std::uint64_t));
    const auto dense_bytes = scratch_.size() * sizeof(std::uint64_t);
    if (dense_bytes < list_bytes && dense_bytes <= sparse_bytes) {
        row->kind = Kind::DenseBitmap;
        if (cursor) row->words.reserve(scratch_.size()+suffix);
        row->words = scratch_;
    } else if (sparse_bytes < list_bytes) {
        row->kind = Kind::SparseBitmap;
        row->ids.assign(touched_.begin(), touched_.end());
        row->words.reserve(touched_.size()+suffix);
        for (const auto word : touched_) row->words.push_back(scratch_[word]);
    } else {
        row->ids.reserve(static_cast<std::size_t>(row->degree));
        for (const auto word : touched_) {
            auto bits = scratch_[word];
            while (bits != 0) {
                row->ids.push_back((word << 6U) + lowest_bit(bits));
                bits &= bits - 1;
            }
        }
        if (row->ids.size() != row->degree)
            throw std::logic_error("cached neighborhood disagrees with FLI degree");
    }
    if (cursor) {
        if (row->kind==Kind::List) row->words.reserve(suffix);
        row->words.push_back(cursor->witness);
        row->words.push_back(cursor->offset);
        row->words.push_back(cursor->scanned);
    }
    return row;
}

ExactNeighborhoodCache::ResumeResult ExactNeighborhoodCache::resume(
    VertexId vertex,std::uint64_t required,bool complete_required) {
    const auto start=std::chrono::steady_clock::now();
    const auto degree=index_.degree(vertex);
    const auto left_degree=complete_required?0:index_.degree(active_vertex_);
    const bool reused=is_partial(vertex);
    ResumeCursor cursor;
    std::uint64_t seen=0,found=0,scanned=0;
    for (const auto word:touched_) scratch_[word]=0;
    touched_.clear();
    auto visit=[&](VertexId v) {
        const auto word=v>>6U;
        const auto bit=std::uint64_t{1}<<(v&63U);
        if (scratch_[word]&bit) return false;
        if (!scratch_[word]) touched_.push_back(word);
        scratch_[word]|=bit;
        ++seen;
        if (!complete_required) found+=(active_[word]&bit)!=0;
        return true;
    };
    if (reused) {
        ++stats_.hits; ++stats_.resume_hits;
        const auto& row=*rows_[vertex];
        const auto size=row.words.size();
        if (size<3) throw std::logic_error("partial cursor missing");
        cursor={row.words[size-3],row.words[size-2],row.words[size-1]};
        stats_.resume_skipped_prefix_entries+=cursor.scanned;
        // Only the set and expansion position persist. Intersection counts
        // always belong to the CURRENT left row, never the previous pair.
        if (row.kind==Kind::List) {
            for (const auto id:row.ids) visit(id);
            stats_.resume_replay_units+=row.ids.size();
        } else {
            seen=row.degree;
            const auto count=row.kind==Kind::DenseBitmap?scratch_.size():row.ids.size();
            for (std::size_t i=0;i<count;++i) {
                const auto word=row.kind==Kind::DenseBitmap?static_cast<VertexId>(i):row.ids[i];
                const auto bits=row.words[i];
                if (bits) { scratch_[word]=bits; touched_.push_back(word); }
            }
            if (!complete_required) {
                static const auto count_bits=bitmap_counter();
                found=count_bits(active_.data(),row.words.data(),
                    row.kind==Kind::DenseBitmap?nullptr:row.ids.data(),count);
            }
            stats_.resume_replay_units+=count;
        }
        unlink(vertex);
        bytes_-=row.bytes();
        rows_[vertex].reset();
    } else {
        ++stats_.misses; ++stats_.resume_new_rows;
        visit(vertex);
    }
    stats_.resume_replay_ms+=std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-start).count();
    if (!complete_required) { ++stats_.resume_checks; ++stats_.streaming_checks; }
    auto upper=[&]() { return std::min(left_degree,found+degree-seen); };
    auto decided=[&]() {
        if (complete_required) return seen==degree;
        ++stats_.streaming_bound_evaluations;
        return seen==degree || found>=required || upper()<required;
    };
    bool done=decided();
    const auto& witnesses=index_.witnesses(vertex);
    while (!done && cursor.witness<witnesses.size()) {
        const auto& posting=index_.posting(witnesses[cursor.witness]);
        while (!done && cursor.offset<posting.size()) {
            // Advance BEFORE a possible early stop: the cursor is next-unread.
            const auto v=posting[cursor.offset++];
            ++scanned; ++cursor.scanned;
            if (visit(v)) done=decided();
            else if (!complete_required) ++stats_.streaming_duplicate_visits;
        }
        if (cursor.offset==posting.size()) { ++cursor.witness; cursor.offset=0; }
    }
    if (!done && seen!=degree) throw std::logic_error("resume exhausted before exact degree");
    const bool complete=seen==degree;
    if (complete_required && !complete) throw std::logic_error("partial left neighborhood");
    const bool answer=found>=required;
    const auto save_start=std::chrono::steady_clock::now();
    auto row=encode_scratch(vertex,seen,complete?nullptr:&cursor);
    if (complete) {
        if (reused) ++stats_.resume_promotions;
        admit(vertex,std::move(row));
    } else if (row->bytes()<=budget_) {
        admit(vertex,std::move(row));
        ++stats_.resume_partial_saves;
    } else {
        ++stats_.resume_partial_drops;
    }
    stats_.resume_save_ms+=std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-save_start).count();
    stats_.resume_new_entries+=scanned;
    const auto elapsed=std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-start).count();
    if (complete_required) {
        stats_.posting_entries+=scanned; stats_.generation_ms+=elapsed;
#ifdef HINSCAN_HOTSPOTS
        auto& work=stats_.hotspots->rows[vertex];
        ++work.generation_calls; work.generation_entries+=scanned; work.generation_ms+=elapsed;
#endif
    } else {
        stats_.streaming_posting_entries+=scanned; stats_.streaming_ms+=elapsed;
        if (complete) ++stats_.single_pass_complete;
        else {
            ++stats_.single_pass_partial;
            if (answer) ++stats_.single_pass_early_accepts;
            else ++stats_.single_pass_early_rejects;
        }
#ifdef HINSCAN_HOTSPOTS
        auto& work=stats_.hotspots->rows[vertex];
        ++work.stream_calls; work.stream_entries+=scanned;
        work.partial_calls+=!complete; work.stream_ms+=elapsed;
#endif
    }
    return {answer,found,complete?found:upper()};
}

const ExactNeighborhoodCache::Row& ExactNeighborhoodCache::get(VertexId v) {
    v = canonical_[v];
    if (resumable_ && is_partial(v)) {
        ++stats_.resume_left_completions;
        resume(v,0,true);
        const auto& row=rows_[v]?*rows_[v]:*transient_;
        if (row.degree!=index_.degree(v)) throw std::logic_error("activation received partial row");
        return row;
    }
    if (rows_[v]) {
        ++stats_.hits;
        touch(v);
        return *rows_[v];
    }
    ++stats_.misses;
    return admit(v, generate(v));
}

const ExactNeighborhoodCache::Row& ExactNeighborhoodCache::admit(
    VertexId v, std::unique_ptr<Row> row) {
    const auto size = row->bytes();
    if (size > budget_) {
        transient_ = std::move(row);
        return *transient_;
    }
    while (tail_ != missing && bytes_ + size > budget_) {
        const auto victim = tail_;
        if (resumable_ && is_partial(victim)) ++stats_.resume_partial_evictions;
        unlink(victim);
        bytes_ -= rows_[victim]->bytes();
        rows_[victim].reset();
        ++stats_.evictions;
    }
    rows_[v] = std::move(row);
    bytes_ += size;
    stats_.peak_bytes = std::max(stats_.peak_bytes, bytes_);
    touch(v);
    return *rows_[v];
}

void ExactNeighborhoodCache::activate(VertexId v) {
    ++stats_.activation_calls;
    if (witness_bounds_ && active_vertex_ != canonical_[v]) {
        // Reserve the preceding odd tag for partial counts in sweep mode.
        const auto step = reverse_witness_counts_ ? 2U : 1U;
        witness_epoch_ += step;
        if (witness_epoch_ == 0) {
            std::fill(witness_epochs_.begin(), witness_epochs_.end(), 0);
            witness_epoch_ = step;
        }
        if (reverse_witness_counts_) witness_sweep_ = {};
    }
    active_vertex_ = canonical_[v];
#ifdef HINSCAN_A9_AUDIT
    OverlapAudit::get(index_).activated(v,active_vertex_,!rows_[active_vertex_]);
#endif
    const auto& row = get(v);
    if (row.kind == Kind::DenseBitmap) {
        active_ = row.words;
        stats_.activation_full_words_written += active_.size();
        if (lean_workspaces_) { active_dense_ = true; active_touched_.clear(); }
    } else {
        if (!lean_workspaces_ || active_dense_) {
            std::fill(active_.begin(), active_.end(), 0);
            stats_.activation_full_words_written += active_.size();
        } else {
            for (const auto word : active_touched_) active_[word] = 0;
            stats_.activation_sparse_words_cleared += active_touched_.size();
        }
        if (lean_workspaces_) { active_dense_ = false; active_touched_.clear(); }
        if (row.kind == Kind::List) {
            for (const auto id : row.ids) {
                if (lean_workspaces_ && active_[id >> 6U] == 0)
                    active_touched_.push_back(id >> 6U);
                active_[id >> 6U] |= std::uint64_t{1} << (id & 63U);
            }
        } else {
            if (lean_workspaces_) active_touched_.assign(row.ids.begin(), row.ids.end());
            for (std::size_t i = 0; i < row.ids.size(); ++i)
                active_[row.ids[i]] = row.words[i];
        }
    }
}

bool ExactNeighborhoodCache::advance_witness_sweep(std::size_t proposed_posting_entries) {
    auto& sweep = witness_sweep_;
    constexpr std::size_t posting_units_per_reverse_unit = 4;
    sweep.remainder += proposed_posting_entries % posting_units_per_reverse_unit;
    auto units = proposed_posting_entries / posting_units_per_reverse_unit +
                 sweep.remainder / posting_units_per_reverse_unit;
    sweep.remainder %= posting_units_per_reverse_unit;
    const auto partial_epoch = witness_epoch_ - 1;
    const auto has_witness = [&] {
        return sweep.witnesses && sweep.next_witness < sweep.witnesses->size();
    };
    const auto has_work = [&] {
        return has_witness() || sweep.bits != 0 || sweep.next_word < active_.size();
    };
    while (units != 0 && has_work()) {
        if (has_witness()) {
            const auto w = (*sweep.witnesses)[sweep.next_witness++];
            auto& tag = witness_epochs_[w];
            if (tag != witness_epoch_) {
                if (tag != partial_epoch) {
                    tag = partial_epoch;
                    witness_counts_[w] = 0;
                }
                ++witness_counts_[w];
            }
        } else if (sweep.bits != 0) {
            const auto vertex = static_cast<VertexId>((sweep.next_word - 1) * 64 +
                                                      lowest_bit(sweep.bits));
            sweep.bits &= sweep.bits - 1;
            sweep.witnesses = &index_.witnesses(vertex);
            sweep.next_witness = 0;
        } else {
            sweep.bits = active_[sweep.next_word++];
        }
        --units;
        ++stats_.reverse_witness_units;
    }
    if (!has_work()) {
        sweep.complete = true;
        ++stats_.reverse_witness_completions;
    }
    return sweep.complete;
}

void ExactNeighborhoodCache::count_witness_prefix(VertexId witness, std::uint64_t missing_limit) {
    const auto& posting = index_.posting(witness);
    auto& count = witness_counts_[witness];
    auto& offset = witness_prefix_offsets_[witness];
    auto& epoch = witness_epochs_[witness];
    if (epoch != witness_epoch_) {
        epoch = witness_epoch_;
        count = 0;
        offset = 0;
    } else if (offset == posting.size()) {
        ++stats_.witness_count_hits;
        return;
    }
    if (offset - count >= missing_limit) return;

    HIN_PROFILE_SCOPE(WitnessCount);
    const std::size_t initial = offset;
    std::size_t scanned = initial;
    constexpr std::size_t chunk_size = 32;
    while (scanned < posting.size() && scanned - count < missing_limit) {
        // If even all remaining entries being misses cannot prove rejection,
        // count the whole suffix with the original branchless inner loop.
        const auto end = posting.size() - count < missing_limit ? posting.size() :
            scanned + std::min(chunk_size, posting.size() - scanned);
        for (; scanned < end; ++scanned) {
            const auto v = posting[scanned];
            count += (active_[v >> 6U] >> (v & 63U)) & 1U;
        }
    }
    offset = static_cast<std::uint32_t>(scanned);
    stats_.witness_entries_read += scanned - initial;
    if (initial != 0) ++stats_.witness_prefix_resumes;
    if (scanned == posting.size()) ++stats_.witness_counts_built;
    else ++stats_.witness_prefix_stops;
}

std::uint64_t ExactNeighborhoodCache::count_witness(VertexId w) {
    const auto& posting = index_.posting(w);
    if (!witness_rows_.empty() && !witness_prepared_[w]) {
        witness_prepared_[w] = true;
        // The FLI posting is sorted and unique. Compress consecutive vertex IDs
        // into nonempty 64-bit words; keep original lists when compression loses.
        // Each witness is considered once, even when the fixed budget is full.
        if (posting.size() >= 64 && stats_.witness_bitmap_bytes < witness_bitmap_budget_) {
            const auto start = std::chrono::steady_clock::now();
            auto row = std::make_unique<Row>();
            VertexId previous = missing;
            for (const auto v : posting) {
                const auto word = v >> 6U;
                if (word != previous) {
                    row->ids.push_back(word);
                    row->words.push_back(0);
                    previous = word;
                }
                row->words.back() |= std::uint64_t{1} << (v & 63U);
            }
            stats_.witness_bitmap_build_entries += posting.size();
            row->ids.shrink_to_fit();
            row->words.shrink_to_fit();
            row->kind = Kind::SparseBitmap;
            const auto dense_bytes = active_.size() * sizeof(std::uint64_t);
            if (dense_bytes < row->ids.size() * sizeof(VertexId) + row->words.size() * sizeof(std::uint64_t)) {
                std::vector<std::uint64_t> dense(active_.size(), 0);
                for (std::size_t i=0; i<row->ids.size(); ++i) dense[row->ids[i]] = row->words[i];
                row->words.swap(dense);
                std::vector<VertexId>().swap(row->ids);
                row->kind = Kind::DenseBitmap;
            }
            if (row->bytes() < posting.size() * sizeof(VertexId) &&
                row->bytes() <= witness_bitmap_budget_ - stats_.witness_bitmap_bytes) {
                stats_.witness_bitmap_bytes += row->bytes();
                witness_rows_[w] = std::move(row);
            }
            stats_.witness_bitmap_build_ms += std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - start).count();
        }
    }
    if (!witness_rows_.empty() && witness_rows_[w]) {
        const auto& row = *witness_rows_[w];
        static const auto count = bitmap_counter();
        ++stats_.witness_bitmap_checks;
        stats_.witness_bitmap_words += row.words.size();
        return count(active_.data(), row.words.data(),
                     row.kind == Kind::DenseBitmap ? nullptr : row.ids.data(), row.words.size());
    }
    std::uint64_t count = 0;
    for (const auto v : posting) count += (active_[v >> 6U] >> (v & 63U)) & 1U;
    stats_.witness_entries_read += posting.size();
    return count;
}

bool ExactNeighborhoodCache::check(VertexId right, std::uint64_t required) {
    return check_impl<false>(right,required,nullptr);
}

bool ExactNeighborhoodCache::check_qualified(VertexId right, std::uint64_t required,
                                              const QualificationEvidence& evidence) {
    if (witness_prefix_offsets_.empty() || canonical_[evidence.source] != active_vertex_)
        throw std::logic_error("invalid qualification source or prefix mode");
#ifdef HINSCAN_A9_AUDIT
    const auto before=stats_;
    const auto result=check_impl<true>(right,required,&evidence);
    OverlapAudit::get(index_).observe(evidence,right,canonical_[right],required,result,
                                      active_,before,stats_);
    return result;
#else
    return check_impl<true>(right,required,&evidence);
#endif
}

template<bool qualified>
bool ExactNeighborhoodCache::check_impl(VertexId right, std::uint64_t required,
                                        const QualificationEvidence* evidence) {
    HIN_PROFILE_SCOPE(AdaptiveCheck);
    if (active_vertex_ == missing) throw std::logic_error("no active neighborhood");
    if (canonical_[right] == active_vertex_) {
        ++stats_.equal_factor_checks;
        return index_.degree(active_vertex_) >= required;
    }
    const auto right_vertex = canonical_[right];
    const auto key = (std::uint64_t{std::min(active_vertex_, right_vertex)} << 32U) |
                     std::max(active_vertex_, right_vertex);
    PairBound* memo = nullptr;
    if (!pair_bounds_.empty()) {
        auto hash = key;
        hash ^= hash >> 30U; hash *= 0xbf58476d1ce4e5b9ULL;
        hash ^= hash >> 27U; hash *= 0x94d049bb133111ebULL;
        hash ^= hash >> 31U;
        memo = &pair_bounds_[hash & (pair_bounds_.size() - 1)];
        if (memo->key == key) {
            if (required <= memo->lower) { ++stats_.pair_bound_hits; return true; }
            if (required > memo->upper) { ++stats_.pair_bound_hits; return false; }
        }
    }
    auto remember = [&](std::uint64_t lower, std::uint64_t upper) {
        if (memo) {
            if (memo->key != key) *memo = PairBound{key, lower, upper};
            else {
                memo->lower = std::max(memo->lower, lower);
                memo->upper = std::min(memo->upper, upper);
            }
        }
    };
    const bool pressure = budget_ == 0 ||
        (stats_.evictions >= 1024 && stats_.misses > stats_.hits / 4);
#ifdef HINSCAN_A12_AUDIT
    // max_missing sums private lengths minus one per private posting.
    // Adding the total witness count upper-bounds all new private reads.
    const auto& witnesses=index_.witnesses(right_vertex);
    PressureAudit::Visit visit_gate(stats_,qualified,bool(rows_[right_vertex]),pressure,
                                    qualified ? evidence->max_missing+witnesses.size() : 0);
    const bool prefix_pressure=visit_gate.enable;
#else
    const bool prefix_pressure=pressure;
#endif
    // N(right) is the UNION of its nonempty witness postings. For the fixed
    // active N(left), max |N(left) intersect S(w)| is a lower bound and their
    // SUM is an upper bound. Overlap is never counted as a lower bound.
    // Only exact counts reach the sum. An incomplete prefix proves exclusion.
    if (witness_bounds_ && (!pressure_only_ || prefix_pressure) &&
        !index_.witnesses(right_vertex).empty()) {
        HIN_PROFILE_SCOPE(WitnessBounds);
        ++stats_.witness_bound_checks;
        std::uint64_t lower = 0, upper = 0;
        const auto right_degree = index_.degree(right_vertex);
        const auto missing_limit = right_degree >= required ? right_degree - required + 1 : 0;
        if (!witness_reuse_anchors_.empty()) {
            ++stats_.witness_reuse_checks;
            const auto anchor = witness_reuse_anchors_[right_vertex];
            if (anchor != missing && witness_epochs_[anchor] == witness_epoch_) {
                const auto hits = witness_counts_[anchor];
                const auto known_missing = witness_prefix_offsets_[anchor] - hits;
                // This posting is contained in the candidate neighborhood.
                // Even an incomplete scan certifies the distinct misses seen.
                if (known_missing >= missing_limit) {
                    ++stats_.witness_reuse_rejects;
                    ++stats_.witness_exclusion_rejects;
                    ++stats_.witness_bound_rejects;
                    remember(hits, std::min(index_.degree(active_vertex_),
                                            right_degree - known_missing));
                    return false;
                }
            }
        }
        std::uint64_t seen_missing = 0, max_missing = 0;
        if constexpr (qualified) max_missing = evidence->max_missing;
        for (const auto w : index_.witnesses(right_vertex)) {
            bool shared = false;
            if constexpr (qualified) {
                shared = evidence->source_tags[w] == evidence->source;
                if (shared) {
                    // S(w) is contained in the active closed neighborhood.
                    const auto size = index_.posting(w).size();
                    auto& offset = witness_prefix_offsets_[w];
                    const auto old = witness_epochs_[w] == witness_epoch_ ? offset : 0U;
                    if (old == size) ++stats_.witness_count_hits;
                    else {
                        stats_.shared_entries_saved += size-old;
                        ++stats_.witness_counts_built;
                    }
                    witness_epochs_[w] = witness_epoch_;
                    offset = static_cast<std::uint32_t>(size);
                    witness_counts_[w] = size;
                } else {
                    count_witness_prefix(w,missing_limit);
                }
            } else if (!witness_prefix_offsets_.empty()) {
                count_witness_prefix(w, missing_limit);
            } else if (witness_epochs_[w] == witness_epoch_) {
                ++stats_.witness_count_hits;
            } else {
                HIN_PROFILE_SCOPE(WitnessCount);
                if (reverse_witness_counts_ && (witness_sweep_.complete ||
                    advance_witness_sweep(index_.posting(w).size()))) {
                    // A completed sweep has counted every active vertex.
                    // Untouched witnesses have zero count for this activation.
                    if (witness_epochs_[w] != witness_epoch_ - 1) witness_counts_[w] = 0;
                    ++stats_.reverse_witness_hits;
                } else if (witness_rows_.empty()) {
                    std::uint64_t count = 0;
                    const auto& posting = index_.posting(w);
                    for (const auto v : posting) count += (active_[v >> 6U] >> (v & 63U)) & 1U;
                    witness_counts_[w] = count;
                    stats_.witness_entries_read += posting.size();
                    ++stats_.witness_counts_built;
                } else {
                    witness_counts_[w] = count_witness(w);
                    ++stats_.witness_counts_built;
                }
                witness_epochs_[w] = witness_epoch_;
            }
            lower = std::max(lower, witness_counts_[w]);
            if (witness_exclusion_) {
                // S(w) is a subset of N[right]. Its members outside N[left]
                // are distinct missing neighbors, even if other witnesses
                // overlap. One witness alone can certify dissimilarity.
                const auto scanned = witness_prefix_offsets_.empty() ?
                    index_.posting(w).size() : witness_prefix_offsets_[w];
                const auto missing = scanned - witness_counts_[w];
                const auto exclusion_upper = std::min(index_.degree(active_vertex_),
                                                       right_degree - missing);
                if (exclusion_upper < required) {
                    ++stats_.witness_exclusion_rejects;
                    ++stats_.witness_bound_rejects;
                    remember(lower, exclusion_upper);
                    return false;
                }
            }
            upper = std::min(right_degree, upper + witness_counts_[w]);
            if (lower >= required) {
                ++stats_.witness_bound_accepts;
                remember(lower, std::min(index_.degree(active_vertex_), right_degree));
                return true;
            }
            if constexpr (qualified) {
                if (evidence->use_budget && !shared) {
                    // An incomplete prefix already returned via single-table exclusion.
                    // Replace the private table's |S|-1 allowance exactly once.
                    const auto hits = witness_counts_[w];
                    const auto length = index_.posting(w).size();
                    if (witness_prefix_offsets_[w] != length || !hits || hits-1 > max_missing)
                        throw std::logic_error("invalid completed private posting");
                    ++stats_.budget_updates;
                    seen_missing += length-hits;
                    max_missing -= hits-1;
                    if (seen_missing > evidence->slack) {
                        const auto distinct = seen_missing-evidence->slack;
                        if (distinct >= missing_limit) {
                            ++stats_.budget_rejects;
                            ++stats_.witness_bound_rejects;
                            remember(lower, right_degree-distinct);
                            return false;
                        }
                    }
                    if (max_missing < missing_limit) {
                        ++stats_.budget_accepts;
                        ++stats_.witness_bound_accepts;
                        remember(right_degree-max_missing, std::min(index_.degree(active_vertex_), right_degree));
                        return true;
                    }
                }
            }
        }
        upper = std::min(upper, index_.degree(active_vertex_));
        remember(lower, upper);
        if (upper < required) {
            ++stats_.witness_bound_rejects;
            return false;
        }
    }
    if (resumable_ && (!rows_[right_vertex] || is_partial(right_vertex))) {
        const auto result=resume(right_vertex,required,false);
        remember(result.lower,result.upper);
        return result.similar;
    }
    // Once repeated evictions show that the working set does not fit, don't
    // fully construct every missing right row merely to evict it immediately.
    // Stream that row with exact distinct-unseen bounds. Left rows still enter
    // the cache, so subsequent reuse can return to the cached path naturally.
    HIN_PROFILE_SCOPE(FullIntersection);
    if (!rows_[right_vertex] && (single_pass_ || pressure)) {
        const auto started = std::chrono::steady_clock::now();
        ++stats_.misses;
        ++stats_.streaming_checks;
        for (const auto word : touched_) scratch_[word] = 0;
        touched_.clear();
        std::uint64_t seen = 0, found = 0, scanned = 0;
        const auto degree = index_.degree(right_vertex);
        const auto left_degree = lean_workspaces_ ? index_.degree(active_vertex_) : 0;
        // Preserve reuse when free cache already accommodates a complete row.
        // Fuse its construction with the intersection instead of stopping early
        // and repeatedly rebuilding the same partial neighborhood. Under pressure
        // no eviction is required merely to finish an already decided predicate.
        const auto row_bound = sizeof(Row) + std::min(
            degree * sizeof(VertexId), scratch_.size() * sizeof(std::uint64_t));
        const bool populate = single_pass_ && row_bound <= budget_ - bytes_;
        auto visit = [&](VertexId v) {
            const auto word = v >> 6U;
            const auto bit = std::uint64_t{1} << (v & 63U);
            if (scratch_[word] & bit) return false;
            if (scratch_[word] == 0) touched_.push_back(word);
            scratch_[word] |= bit;
            ++seen;
            found += (active_[word] & bit) != 0;
            return true;
        };
        auto finish = [&](bool answer, std::uint64_t upper) {
            remember(found, upper);
#ifdef HINSCAN_A9_AUDIT
            if constexpr (qualified)
                OverlapAudit::get(index_).streamed(seen==degree);
#endif
            if (single_pass_) {
                if (seen == degree) {
                    ++stats_.single_pass_complete;
                    // Scratch is the COMPLETE union. Encode it, never regenerate
                    // the posting lists. Admission may evict rows, not active_.
                    admit(right_vertex, encode_scratch(right_vertex));
                } else {
                    ++stats_.single_pass_partial;
                    if (answer) ++stats_.single_pass_early_accepts;
                    else ++stats_.single_pass_early_rejects;
                }
            }
            stats_.streaming_posting_entries += scanned;
            const auto elapsed=std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - started).count();
            stats_.streaming_ms+=elapsed;
#ifdef HINSCAN_HOTSPOTS
            auto& work=stats_.hotspots->rows[right_vertex];
            ++work.stream_calls;
            work.stream_entries+=scanned;
            work.partial_calls+=seen!=degree;
            work.stream_ms+=elapsed;
#endif
            return answer;
        };
        visit(right_vertex);
        if (single_pass_ && !populate) {
            ++stats_.streaming_bound_evaluations;
            const auto upper = std::min(lean_workspaces_ ? left_degree : index_.degree(active_vertex_), found + degree - seen);
            if (found >= required) return finish(true, upper);
            if (upper < required) return finish(false, upper);
        }
        for (const auto w : index_.witnesses(right_vertex)) {
            for (const auto v : index_.posting(w)) {
                const bool fresh = visit(v);
                ++scanned;
                if (!fresh) ++stats_.streaming_duplicate_visits;
                if ((!lean_workspaces_ || fresh) && (single_pass_ ? !populate : (scanned & 63U) == 0)) {
                    ++stats_.streaming_bound_evaluations;
                    const auto upper = single_pass_
                        ? std::min(lean_workspaces_ ? left_degree : index_.degree(active_vertex_), found + degree - seen)
                        : found + degree - seen;
                    if (found >= required) return finish(true, upper);
                    if (upper < required) return finish(false, upper);
                }
            }
        }
        if (seen != degree) throw std::logic_error("streaming neighborhood disagrees with degree");
        return finish(found >= required, found);
    }
    const auto& row = get(right);
#ifdef HINSCAN_HOTSPOTS
    ++stats_.hotspots->rows[right_vertex].cached_checks;
#endif
    std::uint64_t common = 0;
    if (row.kind == Kind::List) {
        ++stats_.list_checks;
        for (std::size_t start = 0; start < row.ids.size(); start += 64) {
            const auto end = std::min(start + 64, row.ids.size());
            for (auto i = start; i < end; ++i) {
                const auto id = row.ids[i];
                common += (active_[id >> 6U] >> (id & 63U)) & 1U;
            }
            stats_.intersection_units += end - start;
            const auto upper = common + row.ids.size() - end;
            if (common >= required) { remember(common, upper); return true; }
            if (upper < required) { remember(common, upper); return false; }
        }
    } else {
        ++stats_.bitmap_checks;
        static const auto count = bitmap_counter();
        common = count(active_.data(), row.words.data(),
                       row.kind == Kind::DenseBitmap ? nullptr : row.ids.data(), row.words.size());
        stats_.intersection_units += row.words.size();
    }
    remember(common, common);
    return common >= required;
}

std::uint64_t ExactNeighborhoodCache::workspace_bytes() const {
    return rows_.capacity() * sizeof(std::unique_ptr<Row>) +
           (previous_.capacity() + next_.capacity() + touched_.capacity() + canonical_.capacity() + active_touched_.capacity()) * sizeof(VertexId) +
           (scratch_.capacity() + active_.capacity() + witness_counts_.capacity()) * sizeof(std::uint64_t) +
           (witness_epochs_.capacity() + witness_prefix_offsets_.capacity()) * sizeof(std::uint32_t) +
           witness_reuse_anchors_.capacity() * sizeof(VertexId) +
           witness_rows_.capacity() * sizeof(std::unique_ptr<Row>) +
           (witness_prepared_.capacity() + 7) / 8;
}
} // namespace hinscan
