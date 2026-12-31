#pragma once
// Shared A13 class compression, row layouts and block scoring.
#include "index/FactorIndex.h"
#include <algorithm>
#include <array>
#include <memory>
#include <type_traits>
#include <string>
#include <limits>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace hinscan::a13 {
using Id=VertexId;
using U=std::uint64_t;
using Clock=std::chrono::steady_clock;
namespace fs=std::filesystem;
constexpr unsigned WIDTH=32, PAGE=8;
constexpr Id none=std::numeric_limits<Id>::max();
static_assert(sizeof(Id)==4 && sizeof(U)==8);
inline double ms(Clock::time_point start) {
    return std::chrono::duration<double,std::milli>(Clock::now()-start).count();
}
inline void check(bool ok,const char* reason) {
    if (!ok) throw std::logic_error(reason);
}
inline U weight(U x) {return __builtin_popcountll(x);}
inline unsigned lowbit(U word) {return __builtin_ctzll(word);}
enum class Mode { Raw, IdOrder, Owner, Hybrid };

struct Classes {
    const FactorIndex& f;
    std::vector<Id> rep,size,degree,of;
    std::vector<std::vector<Id>> posting;
    U incidence=0,upper=0;
    explicit Classes(const FactorIndex& index):f(index),of(f.vertex_count()),posting(f.center_count()) {
        std::vector<Id> order(of.size());
        std::iota(order.begin(),order.end(),0U);
        std::sort(order.begin(),order.end(),[&](Id i,Id j){
            const auto& a=f.witnesses(i);
            const auto& b=f.witnesses(j);
            return a==b?i<j:a<b;
        });
        // Equal nonempty signatures share the smallest original representative.
        Id previous=none;
        for (Id i:order) {
            const auto& row=f.witnesses(i);
            if (previous==none || row.empty() || f.witnesses(previous)!=row) previous=i;
            of[i]=previous;
        }
        // Assign class IDs in order of the first original member.
        for (Id i=0;i<of.size();++i) {
            if (of[i]==i) {
                of[i]=static_cast<Id>(rep.size());
                rep.push_back(i);
                degree.push_back(Id(f.degree(i)));
                size.push_back(0);
                for (Id w:f.witnesses(i)) {
                    auto& p=posting[w];
                    upper+=p.size();
                    ++incidence;
                    p.push_back(of[i]);
                }
            } else of[i]=of[of[i]];
            ++size[of[i]];
            check(degree[of[i]]==f.degree(i),"class degree mismatch");
        }
    }
    const std::vector<Id>& factors(Id i) const {return f.witnesses(rep[i]);}
};

// Compact offset arrays. Keys and masks are separate to avoid struct padding.
struct Layout {
    const Classes& c;
    const Mode mode;
    std::vector<U> factor_offsets{0},offsets,words;
    std::vector<Id> factors,keys,raw,loc,reverse,mass;
    std::vector<unsigned char> format;
    U raw_tables=0,packed_tables=0,nonempty=0;
    double coordinate_ms=0,encode_ms=0;
    explicit Layout(const Classes& data,Mode m):c(data),mode(m) {
        auto start=Clock::now();
        if (mode!=Mode::Raw) {
            const auto n=c.rep.size();
            std::vector<Id> parent(n,none),order(n);
            std::iota(order.begin(),order.end(),0U);
            if (mode!=Mode::IdOrder) for (Id i:order) {
                for (Id w:c.factors(i)) {
                    Id& p=parent[i];
                    if (p==none || c.f.posting(w).size()>c.f.posting(p).size() ||
                        (c.f.posting(w).size()==c.f.posting(p).size() && w<p)) p=w;
                }
            }
            std::sort(order.begin(),order.end(),[&](Id a,Id b){
                if (c.size[a]!=c.size[b]) return c.size[a]<c.size[b];
                return parent[a]!=parent[b]?parent[a]<parent[b]:a<b;
            });
            loc.resize(n);
            unsigned bit=64;
            for (Id i:order) {
                if (bit==64 || mass.back()!=c.size[i]) {
                    mass.push_back(c.size[i]);
                    bit=0;
                    reverse.resize(64*mass.size(),none);
                }
                U position=(mass.size()-1)*64+bit++;
                check(position<none,"tile coordinate exceeds 32 bits");
                loc[i]=Id(position);
                reverse[position]=i;
            }
        }
        coordinate_ms=ms(start);
        start=Clock::now();
        for (Id i=0;i<c.rep.size();++i) {
            const auto& row=c.factors(i);
            factors.insert(factors.end(),row.begin(),row.end());
            factor_offsets.push_back(factors.size());
        }
        std::vector<U> scratch(mass.size());
        std::vector<Id> touched;
        for (const auto& p:c.posting) {
            if (!p.empty()) ++nonempty;
            if (mode!=Mode::Raw) for (Id x:p) {
                const Id pos=loc[x],b=pos/64;
                if (!scratch[b]) touched.push_back(b);
                scratch[b]|=U{1}<<(pos%64);
            }
            const bool pack=!p.empty() && mode!=Mode::Raw &&
                            (mode!=Mode::Hybrid || 3*touched.size()<p.size());
            // Each table starts at offsets[w] in the corresponding storage.
            format.push_back(pack);
            offsets.push_back(pack?keys.size():raw.size());
            if (pack) {
                ++packed_tables;
                for (Id b:touched) {
                    keys.push_back(b);
                    words.push_back(scratch[b]);
                }
            } else {
                raw_tables+=!p.empty();
                raw.insert(raw.end(),p.begin(),p.end());
            }
            lengths.push_back(Id(pack?touched.size():p.size()));
            for (Id b:touched) scratch[b]=0;
            touched.clear();
        }
        encode_ms=ms(start);
        check(raw_tables+packed_tables==nonempty,"posting accounting");
        if (m==Mode::Hybrid) check(payload()<=4*c.incidence,"hybrid payload");
    }
    std::vector<Id> lengths;
    U payload() const {return 4*raw.size()+12*keys.size();}
    U domain() const {return mode==Mode::Raw?c.size.size():mass.size();}
    // Exercise actual writes to a fresh temporary file. This is a factor
    // view, not a query-ready similarity certificate or a stable disk format.
    U serialize(const fs::path& path,bool coords=false) const {
        std::ofstream out(path,std::ios::binary);
        out.exceptions(std::ios::failbit|std::ios::badbit);
        U bytes=0;
        auto put=[&](const auto& a) {
            U count=a.size();
            out.write(reinterpret_cast<const char*>(&count),sizeof(count));
            if (count) out.write(reinterpret_cast<const char*>(a.data()),count*sizeof(a[0]));
            bytes+=sizeof(count)+count*sizeof(a[0]);
        };
        if (coords) {
            put(loc);put(reverse);put(mass);
        } else {
            put(std::array<U,2>{13,static_cast<U>(mode)});
            put(c.of);put(c.size);put(c.degree);
            put(factor_offsets);put(factors);put(format);put(offsets);put(lengths);
            put(raw);put(keys);put(words);
        }
        out.close();
        check(fs::file_size(path)==bytes,"short write");
        return bytes;
    }
    // Read back just the self-generated file. Recompute coordinates without
    // looking at original BRI postings or the materialized coordinate maps.
    double verify_compact(const fs::path& path) const {
        std::ifstream in(path,std::ios::binary);
        in.exceptions(std::ios::badbit|std::ios::failbit);
        auto read=[&](const auto& array) {
            using Item=typename std::decay_t<decltype(array)>::value_type;
            U count=0;
            in.read(reinterpret_cast<char*>(&count),sizeof(count));
            check(count==array.size(),"invalid serialized length");
            std::vector<Item> v(count);
            if (count) in.read(reinterpret_cast<char*>(v.data()),count*sizeof(Item));
            check(std::equal(v.begin(),v.end(),array.begin()),"serialized array mismatch");
            return v;
        };
        read(std::array<U,2>{13,static_cast<U>(mode)});
        read(c.of);
        auto sizes=read(c.size);
        read(c.degree);
        auto starts=read(factor_offsets);
        auto ws=read(factors);
        auto tags=read(format);
        read(offsets);read(lengths);read(raw);read(keys);read(words);
        in.close();
        if (mode==Mode::Raw) return 0;
        const auto start=Clock::now();
        std::vector<Id> order(sizes.size()),parent(sizes.size(),none);
        std::iota(order.begin(),order.end(),0U);
        if (mode!=Mode::IdOrder) {
            std::vector<U> freq(tags.size());
            for (Id i:order) for (U k=starts[i];k<starts[i+1];++k) freq[ws[k]]+=sizes[i];
            for (Id i:order) for (U k=starts[i];k<starts[i+1];++k) {
                Id w=ws[k],p=parent[i];
                if (p==none || freq[w]>freq[p] || (freq[w]==freq[p] && w<p)) parent[i]=w;
            }
        }
        std::sort(order.begin(),order.end(),[&](Id i,Id j){
            if (sizes[i]!=sizes[j]) return sizes[i]<sizes[j];
            return parent[i]!=parent[j]?parent[i]<parent[j]:i<j;
        });
        std::vector<Id> coord(sizes.size()),back,weights;
        U position=0;
        for (Id i:order) {
            if (weights.empty() || weights.back()!=sizes[i] || position%64==0) {
                position=back.size();
                back.resize(position+64,none);
                weights.push_back(sizes[i]);
            }
            coord[i]=Id(position);
            back[position++]=i;
        }
        const auto time=ms(start);
        check(coord==loc && back==reverse && weights==mass,"coordinate rebuild mismatch");
        return time;
    }
    void verify() const {
        std::vector<Id> decoded;
        for (Id w=0;w<format.size();++w) {
            decoded.clear();
            const U end=offsets[w]+lengths[w];
            for (U j=offsets[w];j<end;++j) {
                if (format[w]) {
                    for (U bits=words[j];bits;bits&=bits-1)
                        decoded.push_back(reverse[64ULL*keys[j]+lowbit(bits)]);
                } else decoded.push_back(raw[j]);
            }
            if (format[w]) std::sort(decoded.begin(),decoded.end());
            check(decoded==c.posting[w],"changed posting");
        }
    }
};

struct Work {
    U ids=0,chunks=0,probes=0,pairs=0,containment=0,sum_common=0,rights=0;
    U cells=0,neighbors=0,edges2=0,expanded=0;
    std::array<U,7> rows{};
    double left_ms=0,right_ms=0,score_ms=0;
    U bytes() const {return ids*4+chunks*12;}
};
inline unsigned band(U n) {
    return n<=1?unsigned(n):n<=4?2:n<=16?3:n<=64?4:n<=256?5:6;
}
template<bool Packed>
struct Row {
    using Value=std::conditional_t<Packed,U,unsigned char>;
    std::vector<Value> data;
    std::vector<Id> active;
    explicit Row(U n):data(n) {}
    void set(Id pos,U bit) {
        if (!data[pos]) active.push_back(pos);
        data[pos]|=Value(bit);
    }
    void mark(const Layout& l,Id x) {
        if constexpr (Packed) {
            Id p=l.loc[x];
            set(p/64,U{1}<<(p%64));
        } else set(x,1);
    }
    void expand(const Layout& l,Id i,Work& stats) {
        for (Id x:active) data[x]=0;
        active.clear();
        mark(l,i);
        for (U j=l.factor_offsets[i];j<l.factor_offsets[i+1];++j) {
            Id w=l.factors[j];
            const U start=l.offsets[w],end=start+l.lengths[w];
            if (Packed && l.format[w]) {
                stats.chunks+=l.lengths[w];
                for (U k=start;k<end;++k) set(l.keys[k],l.words[k]);
            } else {
                stats.ids+=l.lengths[w];
                for (U k=start;k<end;++k) mark(l,l.raw[k]);
            }
        }
    }
    template<class F> void each(const Layout& l,F visit) const {
        for (Id x:active) {
            if constexpr (Packed) {
                for (U bits=data[x];bits;bits&=bits-1)
                    visit(l.reverse[64ULL*x+lowbit(bits)]);
            } else visit(x);
        }
    }
    U intersect(const Row& rhs,const Layout& l,Work& s) const {
        if (active.size()>rhs.active.size()) return rhs.intersect(*this,l,s);
        s.probes+=active.size();
        U common=0;
        for (Id x:active) {
            if constexpr (Packed) common+=weight(data[x]&rhs.data[x])*l.mass[x];
            else if (rhs.data[x]) common+=l.c.size[x];
        }
        return common;
    }
};

template<bool Packed>
void full_pass(const Layout& l,Work& stats) {
    Row<Packed> row(l.domain());
    const auto& c=l.c;
    for (Id i=0;i<c.size.size();++i) {
        row.expand(l,i,stats);
        U degree=0,classes=0;
        for (Id k:row.active) {
            if constexpr (Packed) {
                U count=weight(row.data[k]);
                degree+=count*l.mass[k];
                classes+=count;
            } else {++classes;degree+=c.size[k];}
        }
        check(degree==c.degree[i],"wrong weighted degree");
        ++stats.rows[band(row.active.size())];
        stats.cells+=row.active.size();
        stats.neighbors+=classes;
        stats.edges2+=classes-1;
        stats.expanded+=(degree-1)*c.size[i];
    }
    check(!(stats.edges2%2) && stats.edges2/2<=c.upper,"invalid class graph count");
    check(stats.expanded==2*c.f.stats().exact_projected_edges,"projection count mismatch");
}

// Independent sample oracle. Build from the uncompressed incidence data,
// using a per-source bit in each class. Hold no array of projected edges.
struct Oracle {
    const Classes& c;
    std::vector<unsigned> seen;
    std::vector<Id> touched,stamp;
    Id epoch=0;
    explicit Oracle(const Classes& cls):c(cls),seen(c.size.size()),stamp(c.size.size()) {}
    void begin(Id first,Id stop) {
        for (Id x:touched) seen[x]=0;
        touched.clear();
        for (Id i=first;i<stop;++i) {
            auto mark=[&](Id x){
                if (!seen[x]) touched.push_back(x);
                seen[x]|=1U<<(i-first);
            };
            mark(i);
            for (Id w:c.factors(i)) for (Id x:c.posting[w]) mark(x);
        }
    }
    void verify(Id j,unsigned requested,const std::array<U,WIDTH>& scores) {
        if (++epoch==0) { std::fill(stamp.begin(),stamp.end(),0);++epoch; }
        std::array<U,WIDTH> expected{};
        auto visit=[&](Id x) {
            if (stamp[x]==epoch) return;
            stamp[x]=epoch;
            for (unsigned bits=seen[x]&requested;bits;bits&=bits-1)
                expected[lowbit(bits)]+=c.size[x];
        };
        visit(j);
        for (Id w:c.factors(j)) for (Id x:c.posting[w]) visit(x);
        check(expected==scores,"sampled common count mismatch");
    }
};

template<bool Packed>
struct Batch {
    const Layout& l;
    std::vector<Row<Packed>> left,right;
    std::vector<unsigned> wanted;
    std::vector<Id> touched;
    explicit Batch(const Layout& layout):l(layout),wanted(l.c.size.size()) {
        const U n=l.domain();
        for (unsigned i=0;i<WIDTH;++i) left.emplace_back(n);
        for (unsigned i=0;i<PAGE;++i) right.emplace_back(n);
    }
    struct Ignore { void operator()(Id,Id,Id) const {} };
    template<class Sink=Ignore>
    void run(Id first,Work& s,Oracle* oracle,Sink consume={}) {
        const auto& c=l.c;
        const Id stop=Id(std::min<U>(U(first)+WIDTH,c.size.size()));
        auto start=Clock::now();
        for (Id v:touched) wanted[v]=0;
        touched.clear();
        for (Id i=first;i<stop;++i) {
            auto& row=left[i-first];
            row.expand(l,i,s);
            row.each(l,[&](Id j){
                if (j<=i) return;
                if (!wanted[j]) touched.push_back(j);
                wanted[j]|=1U<<(i-first);
            });
        }
        std::sort(touched.begin(),touched.end());
        s.left_ms+=ms(start);
        if (oracle) {
            oracle->begin(first,stop);
            U expected=0;
            for (Id j:oracle->touched) {
                if (j<=first) continue;
                const unsigned possible=j>=stop ? ~0U : (1U<<(j-first))-1;
                const auto bits=oracle->seen[j]&possible;
                check(wanted[j]==bits,"missing or extra candidate");
                expected+=bits!=0;
            }
            check(expected==touched.size(),"wrong number of distinct right endpoints");
        }
        for (U a=0;a<touched.size();a+=PAGE) {
            const U end=std::min<U>(a+PAGE,touched.size());
            std::array<std::array<U,WIDTH>,PAGE> scores{};
            std::array<unsigned,PAGE> needs{};
            start=Clock::now();
            for (U k=a;k<end;++k) {
                const Id j=touched[k];
                const auto& y=c.factors(j);
                for (unsigned bits=wanted[j];bits;bits&=bits-1) {
                    const auto p=lowbit(bits);
                    const Id i=first+p;
                    const auto& x=c.factors(i);
                    if (std::includes(x.begin(),x.end(),y.begin(),y.end()) ||
                        std::includes(y.begin(),y.end(),x.begin(),x.end())) {
                        ++s.containment;
                        scores[k-a][p]=std::min(c.degree[i],c.degree[j]);
                    } else needs[k-a]|=1U<<p;
                }
                if (j>=stop && needs[k-a]) {
                    right[k-a].expand(l,j,s);
                    ++s.rights;
                }
            }
            s.right_ms+=ms(start);
            start=Clock::now();
            for (U k=a;k<end;++k) {
                const Id j=touched[k];
                const auto& r=j<stop ? left[j-first] : right[k-a];
                for (unsigned bits=wanted[j];bits;bits&=bits-1) {
                    const unsigned p=lowbit(bits);
                    auto& value=scores[k-a][p];
                    if (needs[k-a]&(1U<<p)) value=left[p].intersect(r,l,s);
                    consume(first+p,j,Id(value));
                    s.sum_common+=value;
                    ++s.pairs;
                }
            }
            s.score_ms+=ms(start);
            if (oracle) for (U k=a;k<end;++k)
                oracle->verify(touched[k],wanted[touched[k]],scores[k-a]);
        }
    }
};
} // namespace hinscan::a13
