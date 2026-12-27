#include "scan/NeighborhoodMask.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace hinscan {
namespace {
using Word = std::uint64_t;
constexpr Word stripe = 0x1111111111111111ULL;
constexpr auto saturated = std::numeric_limits<std::uint32_t>::max();

// Same low bits at every resolution, independent of rank and traversal order.
std::uint32_t bucket(VertexId v) {
    std::uint32_t x = v + 20261225U;
    x ^= x >> 16;
    x *= 0x7feb352dU;
    x ^= x >> 15;
    x *= 0x846ca68bU;
    return (x ^ (x >> 16)) & 1023U;
}

inline unsigned count(Word x) {
    x -= (x>>1) & 0x5555555555555555ULL;
    x = (x & 0x3333333333333333ULL) + ((x>>2) & 0x3333333333333333ULL);
    return static_cast<unsigned>((((x+(x>>4)) & 0x0f0f0f0f0f0f0f0fULL) *
                                  0x0101010101010101ULL) >> 56);
}

void set_bit(Word* dest, unsigned words, unsigned code) {
    dest[(code>>6) & (words-1)] |= Word{1} << (code&63);
}
} // namespace

unsigned NeighborhoodMask::posting_occupancy(const std::vector<VertexId>& posting) {
    if (posting.empty()) return 0;
    Word temp[16]{};
    for (const auto v : posting) set_bit(temp,16,bucket(v));
    unsigned total=0;
    for (const auto word : temp) total+=count(word);
    return total;
}

unsigned NeighborhoodMask::width(Word d, const SimilarityThreshold& eps) {
    if (d<=2) return 0;
    auto t = eps.required_common_neighbors(d,d);
    while (!eps.certifies_common(t,d,d)) ++t;
    while (t && eps.certifies_common(t-1,d,d)) --t;
    // This expectation selects storage only, never a similarity decision.
    for (unsigned bits : {64U,256U,1024U}) {
        if (bits<d-t+1) continue;
        const double q = 1.0-1.0/bits;
        if (bits*std::pow(q,d)*(1-std::pow(q,d-2)) >= d-t+1) return bits;
    }
    return 0;
}

void NeighborhoodMask::build(const FactorIndex& index, const SimilarityThreshold& eps,
                             const std::vector<VertexId>& order, MaskMode mode, MaskStats& s) {
    const auto begin = std::chrono::steady_clock::now();
    const std::size_t n = index.vertex_count();
    if (order.size()!=n || !words_.empty() || !offsets_.empty())
        throw std::logic_error("invalid mask build");
    switch (mode) {
        case MaskMode::Fixed64: fixed_=1; break;
        case MaskMode::Fixed256: fixed_=4; break;
        case MaskMode::Fixed1024: fixed_=16; break;
        case MaskMode::Partition: parts_.resize(n); break;
        case MaskMode::Adaptive: break;
        default: throw std::invalid_argument("unknown neighborhood mask");
    }
    if (!fixed_) {
        offsets_.resize(n+1);
        Word last = 0;
        unsigned length = 0;
        for (auto u : order) {
            const auto d = index.degree(u);
            if (last!=d) {
                length = width(d,eps)/64;
                last = d;
            }
            offsets_[u+1] = length;
        }
        for (std::size_t i=0; i<n; ++i) offsets_[i+1] += offsets_[i];
    }
    words_.resize(fixed_ ? n*fixed_ : offsets_.back());
    occupied_.resize(n);
    for (VertexId u=0; u<n; ++u) {
        const unsigned length = size(u);
        if (!length) { ++s.rows0; continue; }
        if (length==1) ++s.rows64;
        else if (length==4) ++s.rows256;
        else ++s.rows1024;
        const auto code = bucket(u);
        // Every nonempty factor row already contains self in each posting.
        if (index.witnesses(u).empty()) set_bit(words_.data()+start(u),length,code);
        if (!parts_.empty()) parts_[u].raw[code&3] = 1;
    }
    for (VertexId w=0; w<index.center_count(); ++w) {
        const auto& posting = index.posting(w);
        if (posting.empty()) continue;
        unsigned widths = 0;
        if (fixed_) widths = fixed_;
        else for (auto u : posting) widths |= size(u);
        if (!widths) continue;
        const unsigned top = widths>=16 ? 16 : widths>=4 ? 4 : 1;
        Word table[16]{}, medium[4]{}, small{};
        std::array<Word,4> counts{};
        for (auto u : posting) {
            // Even a vertex with no allocated mask must contribute to others.
            const auto code = bucket(u);
            set_bit(table,top,code);
            if (!parts_.empty()) ++counts[code&3];
        }
        s.build_entries += posting.size();
        const Word* levels[17]{};
        levels[top] = table;
        if (top==16 && (widths&5U)) {
            for (unsigned k=0; k<16; ++k) medium[k&3] |= table[k];
            levels[4] = medium;
            s.build_words += 12;
        }
        if (top>=4 && (widths&1U)) {
            for (unsigned k=0; k<4; ++k) small |= levels[4][k];
            levels[1] = &small;
            s.build_words += 3;
        }
        for (auto u : posting) {
            const unsigned length = size(u);
            if (!length) continue;
            auto* out = words_.data()+start(u);
            for (unsigned k=0; k<length; ++k) out[k] |= levels[length][k];
            s.build_words += length;
            if (!parts_.empty()) {
                const auto own = bucket(u)&3;
                auto& raw = parts_[u].raw;
                for (unsigned g=0; g<4; ++g) {
                    const Word next = raw[g] + counts[g] - (g==own);
                    raw[g] = static_cast<std::uint32_t>(std::min<Word>(saturated,next));
                }
                s.partition_updates += 4;
            }
        }
    }
    for (VertexId u=0; u<n; ++u) {
        const auto length = size(u);
        s.build_words += length;
        for (unsigned k=0; k<length; ++k) {
            const auto x = words_[start(u)+k];
            occupied_[u] += count(x);
            if (!parts_.empty())
                for (unsigned g=0; g<4; ++g)
                    parts_[u].occupied[g] += count(x & (stripe<<g));
        }
        if (occupied_[u]>index.degree(u)) throw std::logic_error("mask exceeds degree");
    }
    s.data_bytes = words_.capacity()*sizeof(Word);
    s.partition_bytes = parts_.capacity()*sizeof(Partition);
    s.meta_bytes = s.partition_bytes + offsets_.capacity()*sizeof(std::size_t) +
                   occupied_.capacity()*sizeof(std::uint16_t);
    s.build_ms = std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-begin).count();
}

#if defined(__GNUC__) && !defined(__clang__) && defined(__linux__) && defined(__x86_64__)
__attribute__((target_clones("popcnt","default")))
#endif
Word NeighborhoodMask::upper(VertexId u, VertexId v, Word du, Word dv,
                             Word shared, MaskStats& s) const {
    unsigned a=size(u), b=size(v);
    if (!a || !b) {
        ++s.skipped;
        return std::min(du,dv);
    }
    ++s.tests;
    s.read_words += a+b;
    if (a<b) {
        std::swap(a,b);
        std::swap(u,v);
        std::swap(du,dv);
    }
    const auto* left = words_.data()+start(u);
    const auto* right = words_.data()+start(v);
    if (a==b && parts_.empty()) {
        Word common=0;
        for (unsigned k=0; k<a; ++k) common += count(left[k]&right[k]);
        return common + std::min(du-occupied_[u],dv-occupied_[v]);
    }
    s.mixed += a!=b;
    Word mx=0, my=0;
    std::array<unsigned,4> missing_x{}, missing_y{};
    Word shared_bits=0;
    // For each coarse word, visit its native children once. A coarse miss
    // certifies every occupied fine bin, not just a single parent.
    for (unsigned k=0; k<b; ++k) {
        const Word y=right[k];
        Word folded=0;
        for (unsigned p=k; p<a; p+=b) {
            const Word x=left[p], only=x & ~y;
            folded |= x;
            if (parts_.empty()) mx += count(only);
            else for (unsigned g=0; g<4; ++g) missing_x[g] += count(only & (stripe<<g));
        }
        const Word only=y & ~folded;
        shared_bits |= folded & y;
        if (parts_.empty()) my += count(only);
        else for (unsigned g=0; g<4; ++g) missing_y[g] += count(only & (stripe<<g));
    }
    if (parts_.empty()) return std::min(du-mx,dv-my);
    const auto gu=bucket(u)&3, gv=bucket(v)&3;
    auto available = [&](VertexId x, Word d, unsigned other, unsigned g) {
        const auto& part=parts_[x];
        const Word cap=d-occupied_[x]+part.occupied[g];
        // Saturation discards the raw bound; subtracting from a clamped
        // counter could underestimate the true intersection.
        if (part.raw[g]==saturated) return cap;
        return std::min(cap,part.raw[g] - (g==other ? shared-1 : 0));
    };
    Word total=0;
    for (unsigned g=0; g<4; ++g) {
        mx += missing_x[g];
        my += missing_y[g];
        if (shared_bits & (stripe<<g))
            total += std::min(available(u,du,gv,g)-missing_x[g],
                              available(v,dv,gu,g)-missing_y[g]);
    }
    return std::min({du-mx,dv-my,total});
}
} // namespace hinscan
