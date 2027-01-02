#include "index/A13Certificate.h"
#include "index/A16RowCache.h"
#include "scan/ScanCommon.h"

namespace hinscan::a13 {
namespace {
__extension__ using Wide=unsigned __int128;
struct Link {Id v,common;};

// At most M-1 directed links per row, plus one residual spanning forest.
// The scorer delivers every unordered adjacent class pair exactly once.
class Builder {
    // Replay also works without a FactorIndex or witness expansion.
    struct ClassView { const std::vector<Id>& size; const std::vector<Id>& degree; };
    ClassView c;
    const Id maximum;
    BuildStats& stats;
    std::vector<std::vector<Link>> tops;
    std::vector<U> votes;
    std::vector<Edge> forest,buffer;

    bool contains(Id u,Id v) const {
        for (const auto& x:tops[u]) if (x.v==v) return true;
        return false;
    }
    bool stronger(const Edge& x,const Edge& y) const {
        const Wide a=Wide(x.common)*x.common*c.degree[y.u]*c.degree[y.v];
        const Wide b=Wide(y.common)*y.common*c.degree[x.u]*c.degree[x.v];
        if (a!=b) return a>b;
        return x.u!=y.u?x.u>y.u:x.v>y.v;
    }
    void flush() {
        if (buffer.empty()) return;
        const auto start=Clock::now();
        ++stats.batches;
        stats.sorted+=buffer.size();
        auto before=[this](const Edge& a,const Edge& b){return stronger(a,b);};
        std::sort(buffer.begin(),buffer.end(),before);
        // The old forest is already in descending order.
        std::vector<Edge> out;
        out.reserve(std::min(c.size.size(),forest.size()+buffer.size()));
        detail::DisjointSet sets(c.size.size());
        std::size_t a=0,b=0;
        while (a<forest.size() || b<buffer.size()) {
            const auto& e=(b==buffer.size() ||
                    (a<forest.size() && before(forest[a],buffer[b])))?forest[a++]:buffer[b++];
            if (sets.find(e.u)==sets.find(e.v)) continue;
            sets.unite(e.u,e.v);
            out.push_back(e);
        }
        forest.swap(out);
        buffer.clear();
        stats.forest_ms+=ms(start);
    }
    void emit(Id i,Id j,Id common) {
        buffer.push_back({std::min(i,j),std::max(i,j),common});
        ++stats.residual;
        if (buffer.size()>=c.size.size()) flush();
    }
    bool offer(Id i,Link x) {
        if (c.size[i]>=maximum) return false;
        auto& row=tops[i];
        // The degree of i cancels when comparing scores in one row.
        auto greater=[this](const Link& a,const Link& b) {
            const Wide l=Wide(a.common)*a.common*c.degree[b.v];
            const Wide r=Wide(b.common)*b.common*c.degree[a.v];
            return l!=r?l>r:a.v>b.v;
        };
        if (votes[i]>=maximum && !greater(x,row.back())) return false;
        auto pos=std::lower_bound(row.begin(),row.end(),x,greater);
        row.insert(pos,x);
        votes[i]+=c.size[x.v];
        while (votes[i]-c.size[row.back().v]>=maximum) {
            Link old=row.back();
            row.pop_back();
            votes[i]-=c.size[old.v];
            // An evicted link cannot re-enter. Only its last owner emits it.
            if (!contains(old.v,i)) emit(i,old.v,old.common);
        }
        return true;
    }
public:
    Builder(const std::vector<Id>& size,const std::vector<Id>& degree,Id m,BuildStats& s)
        :c{size,degree},maximum(m),stats(s),tops(c.size.size()),votes(c.size.begin(),c.size.end()) {
        buffer.reserve(c.size.size());
    }
    void submit(Id i,Id j,Id common) {
        check(i<j && common>=U(c.size[i])+c.size[j] &&
              common<=std::min(c.degree[i],c.degree[j]),"invalid score");
        const bool a=offer(i,{j,common});
        const bool b=offer(j,{i,common});
        if (!a && !b) emit(i,j,common);
    }
    std::vector<Edge> finish() {
        flush();
        stats.forest=forest.size();
        check(stats.forest<c.size.size() || c.size.empty(),"not a forest");
        const auto start=Clock::now();
        for (Id i=0;i<tops.size();++i) {
            check(tops[i].size()<maximum,"oversized top list");
            for (auto entry:tops[i]) {
                const auto j=entry.v;
                if (i>j && contains(j,i)) continue;
                forest.push_back({std::min(i,j),std::max(i,j),entry.common});
            }
        }
        stats.protected_edges=forest.size()-stats.forest;
        check(stats.protected_edges+stats.residual==stats.pairs && stats.residual==stats.sorted,
              "incomplete edge partition");
        stats.pack_ms=ms(start);
        return std::move(forest);
    }
};

// Layout and class IDs never change. ID orientation and cost orientation
// each choose one direction per unordered pair, even across source blocks.
struct SourceOrder {
    std::vector<Id> order,rank;
    std::vector<U> cost;
    bool grouped=false,expensive_first=false;
    Id vertex(Id r) const {return grouped?order[r]:r;}
    Id position(Id i) const {return grouped?rank[i]:i;}
    bool owns(Id i,Id j) const {
        if (expensive_first && cost[i]!=cost[j]) return cost[i]>cost[j];
        return i<j;
    }

    SourceOrder(const Layout& l,BuildOrder mode,BuildStats& b) {
        if (mode==BuildOrder::Original) return;
        const auto& c=l.c;
        const auto n=c.size.size();
        order.resize(n);
        std::iota(order.begin(),order.end(),0U);
        rank.resize(n);
        cost.assign(n,0);
        std::vector<Id> owner(n,none);
        for (Id i:order) for (Id w:c.factors(i)) {
            Id& p=owner[i];
            if (p==none || c.f.posting(w).size()>c.f.posting(p).size() ||
                (c.f.posting(w).size()==c.f.posting(p).size() && w<p)) p=w;
            cost[i]+=l.lengths[w];
        }
        std::sort(order.begin(),order.end(),[&](Id i,Id j){
            return owner[i]!=owner[j]?owner[i]<owner[j]:i<j;
        });
        for (Id r=0;r<n;++r) rank[order[r]]=r;
        // Options: 0 original, 1 grouped, 2 original + cost, 3 grouped + cost.
        b.selected=mode==BuildOrder::Grouped?1:3;
        if (mode==BuildOrder::Auto) {
            estimate(l,b);
            b.selected=0;
            for (unsigned k=1;k<4;++k) {
                const auto& x=b.estimates[k];
                const auto& y=b.estimates[b.selected];
                if (x.items<y.items || (x.items==y.items && x.builds<y.builds)) b.selected=k;
            }
        }
        grouped=b.selected&1;
        expensive_first=b.selected&2;
    }

    // One extra pass over rows. For target j, each eligible external block
    // builds j exactly once. Timestamps avoid a per-j scan of all blocks.
    void estimate(const Layout& l,BuildStats& b) const {
        Row<true> row(l.domain());
        Work ignored;
        const auto width=b.width;
        std::vector<std::array<Id,4>> last((rank.size()+width-1)/width);
        for (auto& record:last) record.fill(none);
        for (Id j=0;j<rank.size();++j) {
            row.expand(l,j,ignored);
            row.each(l,[&](Id i){
                const bool natural=i<j;
                const bool oriented=cost[i]==cost[j]?natural:cost[i]>cost[j];
                if (!natural && !oriented) return;
                const Id flat=i/width,group=rank[i]/width;
                const bool outside=flat!=j/width,apart=group!=rank[j]/width;
                if (!outside && !apart) return;
                if (contained(l.c.factors(i),l.c.factors(j))) return;
                for (unsigned k=0;k<4;++k) {
                    if (!(k&2?oriented:natural) || !(k&1?apart:outside)) continue;
                    Id& stamp=last[k&1?group:flat][k];
                    if (stamp==j) continue;
                    stamp=j;
                    ++b.estimates[k].builds;
                    b.estimates[k].items+=cost[j];
                }
            });
        }
    }
};

template<bool Packed,unsigned Block,class Cache=void>
void process(const Layout& l,Builder& builder,BuildStats& stats,Work& work,const SourceOrder& plan,
             Cache* cache=nullptr) {
    Batch<Packed,Block> batch(l);
    for (U i=0;i<l.c.size.size();i+=Block)
        batch.run(Id(i),work,nullptr,[&](Id u,Id v,Id common){builder.submit(u,v,common);},plan,cache);
    stats.scratch_bytes=batch.wanted.capacity()*sizeof(RequestMask<Block>)+batch.touched.capacity()*sizeof(Id);
    for (const auto* rows:{&batch.left,&batch.right}) for (const auto& r:*rows)
        stats.scratch_bytes+=r.data.capacity()*sizeof(r.data[0])+r.active.capacity()*sizeof(Id);
}

template<bool Packed>
void score(const Layout& l,Builder& builder,BuildStats& stats,U pair_limit,BuildOrder mode,
           CacheMode cache=CacheMode::Off,U budget=0) {
    Work total;
    auto start=Clock::now();
    std::vector<Id> cells;
    if (cache!=CacheMode::Off) cells.resize(l.c.size.size());
    full_pass<Packed>(l,total,cells.empty()?nullptr:&cells);
    stats.degrees_ms=ms(start);
    check(!pair_limit || total.edges2/2<=pair_limit,"class pair limit exceeded");
    start=Clock::now();
    SourceOrder plan(l,mode,stats);
    stats.plan_ms=ms(start);
    Work work;
    start=Clock::now();
    if constexpr (Packed) {
        if (cache!=CacheMode::Off) {
            A16RowCache rows(l,plan.rank,plan.cost,cells,cache,budget,stats.cache);
            start=Clock::now();
            process<true,64>(l,builder,stats,work,plan,&rows);
            rows.verify(work);
        } else if (stats.width==256) process<true,256>(l,builder,stats,work,plan);
        else if (stats.width==64) process<true,64>(l,builder,stats,work,plan);
        else process<true,WIDTH>(l,builder,stats,work,plan);
    } else process<false,WIDTH>(l,builder,stats,work,plan);
    stats.scoring_ms=ms(start)-stats.forest_ms;
    check(work.pairs==total.edges2/2,"class edge count mismatch");
    stats.pairs=work.pairs;
    stats.probes=work.probes;
    stats.rights=work.rights;
    stats.containment=work.containment;
    stats.common_sum=work.sum_common;
    stats.left_ms=work.left_ms;
    stats.contains_ms=work.contains_ms;
    stats.right_ms=work.right_ms-work.contains_ms;
    stats.intersection_ms=work.score_ms;
    stats.top_ms=work.submit_ms-stats.forest_ms;
    stats.right_items=work.right_items;
    stats.external=work.external;
    stats.local_pairs=work.local_pairs;
    check(work.local_pairs+work.external+work.containment==work.pairs,"pair partition changed");
    if (mode==BuildOrder::Auto) {
        const auto& e=stats.estimates[stats.selected];
        check(e.builds==work.rights && e.items==work.right_items,"schedule estimate mismatch");
    }
}
} // namespace

Certificate Certificate::build(const FactorIndex& f,const std::string& name,Id maximum,
                               Mode mode,BuildStats& stats,U pair_limit,BuildOrder order,unsigned width,
                               CacheMode cache,U budget) {
    check(maximum>=2,"M must include self and be at least 2");
    check(cache==CacheMode::Off || (order==BuildOrder::Grouped && width==64 && mode==Mode::Owner),
          "A16 cache requires owner grouped64");
    check(order==BuildOrder::Original || mode==Mode::Owner,"scheduling experiment requires owner");
    stats={};
    check(width==WIDTH || ((width==64 || width==256) && mode==Mode::Owner),
          "supported widths: 32, and 64 or 256 for owner");
    stats.width=width;
    auto start=Clock::now();
    Classes c(f);
    stats.classes=c.size.size();
    stats.original_edges=f.stats().exact_projected_edges;
    stats.classes_ms=ms(start);
    Certificate output;
    output.path=name;
    output.maximum=maximum;
    {
        Builder builder(c.size,c.degree,maximum,stats);
        {
            start=Clock::now();
            Layout layout(c,mode);
            stats.layout_ms=ms(start);
            if (mode==Mode::Raw) score<false>(layout,builder,stats,pair_limit,order);
            else score<true>(layout,builder,stats,pair_limit,order,cache,budget);
        }
        output.edges=builder.finish();
    }
    start=Clock::now();
    output.of=std::move(c.of);
    output.size=std::move(c.size);
    output.degree=std::move(c.degree);
    for (const auto& p:c.posting) if (p.size()>1) {
        output.roles.push_back(Id(p.size()));
        output.roles.insert(output.roles.end(),p.begin(),p.end());
    }
    stats.pack_ms+=ms(start);
    return output;
}

namespace {
// Format v1 is little-endian. The checksum detects accidental corruption.
constexpr U magic=0x3130303331414e48ULL;
U checksum(U value,const void* ptr,std::size_t length) {
    auto bytes=static_cast<const unsigned char*>(ptr);
    for (std::size_t i=0;i<length;++i) value=(value^bytes[i])*1099511628211ULL;
    return value;
}
void native_endian() {
    unsigned int x=1;
    check(*reinterpret_cast<unsigned char*>(&x)==1,"little-endian host required");
}
} // namespace

void Certificate::save(const fs::path& file) const {
    native_endian();
    check(!fs::exists(file),"refusing to replace an existing certificate");
    auto temp=file;
    temp+=".partial";
    check(!fs::exists(temp),"partial file exists");
    if (file.has_parent_path()) fs::create_directories(file.parent_path());
    std::ofstream out(temp,std::ios::binary);
    out.exceptions(std::ios::failbit|std::ios::badbit);
    U sum=14695981039346656037ULL;
    auto put=[&](const auto& a){
        auto bytes=a.size()*sizeof(a[0]);
        if (!bytes) return;
        sum=checksum(sum,a.data(),bytes);
        out.write(reinterpret_cast<const char*>(a.data()),bytes);
    };
    put(std::array<U,7>{magic,maximum,path.size(),of.size(),degree.size(),edges.size(),roles.size()});
    put(path);put(of);put(degree);put(edges);put(roles);
    out.write(reinterpret_cast<const char*>(&sum),sizeof(sum));
    out.close();
    fs::rename(temp,file);
}

Certificate Certificate::load(const fs::path& file) {
    native_endian();
    U remaining=fs::file_size(file);
    std::ifstream in(file,std::ios::binary);
    in.exceptions(std::ios::failbit|std::ios::badbit);
    U sum=14695981039346656037ULL;
    auto get=[&](auto& a,U count) {
        check(count<=remaining/sizeof(a[0]),"truncated certificate");
        a.resize(count);
        auto bytes=a.size()*sizeof(a[0]);
        if (!bytes) return;
        remaining-=bytes;
        in.read(reinterpret_cast<char*>(a.data()),bytes);
        sum=checksum(sum,a.data(),bytes);
    };
    std::vector<U> head;
    get(head,7);
    const auto n=head[3],g=head[4];
    check(head[0]==magic && head[1]>=2 && head[1]<=none && head[2]>0 &&
          g<=n && n<=none && head[5]<=g*head[1] && head[5]<=g*(g?g-1:0)/2,
          "invalid certificate header");
    Certificate idx;
    idx.maximum=Id(head[1]);
    get(idx.path,head[2]);get(idx.of,n);get(idx.degree,g);get(idx.edges,head[5]);get(idx.roles,head[6]);
    check(remaining==sizeof(U),"wrong certificate size");
    U expected=0;
    in.read(reinterpret_cast<char*>(&expected),sizeof(expected));
    check(sum==expected,"corrupt certificate checksum");
    idx.size.resize(g);
    for (Id i:idx.of) {
        check(i<g,"bad vertex class");
        ++idx.size[i];
    }
    for (Id i=0;i<g;++i)
        check(idx.size[i] && idx.size[i]<=idx.degree[i] && idx.degree[i]<=n,"bad class degree");
    for (const auto& e:idx.edges)
        check(e.u<e.v && e.v<g && e.common>=U(idx.size[e.u])+idx.size[e.v] &&
              e.common<=std::min(idx.degree[e.u],idx.degree[e.v]),"invalid edge");
    for (U j=0;j<idx.roles.size();) {
        U length=idx.roles[j++];
        check(length>=2 && length<=idx.roles.size()-j,"bad role posting");
        for (U k=0;k<length;++k,++j)
            check(idx.roles[j]<g && (!k || idx.roles[j]>idx.roles[j-1]),"bad posting ID");
    }
    return idx;
}

void Certificate::shrink(Id target,BuildStats& stats) {
    check(target>=2 && target<maximum,"target M must be smaller than source M");
    stats={};
    stats.classes=size.size();
    stats.pairs=edges.size();
    // Under the same total edge order, lowering M only removes protected
    // edges. Every new forest edge was previously protected or in the forest.
    Builder replay(size,degree,target,stats);
    for (const Edge& e:edges) replay.submit(e.u,e.v,e.common);
    auto reduced=replay.finish();
    check(reduced.size()<=edges.size(),"replay increased edge count");
    edges=std::move(reduced);
    maximum=target;
}

PscanOnFliResult Certificate::query(const SimilarityThreshold& eps,Id mu,QueryStats& stats,bool extend) const {
    // Every omitted active edge has an active residual path. Its endpoints
    // have M protected votes plus at least one distinct forest neighbor.
    check(covers(mu,extend),"mu outside certificate range");
    check(eps.numerator && eps.numerator<=eps.denominator,"bad epsilon");
    stats={};
    auto start=Clock::now();
    const auto g=size.size(),n=of.size();
    auto votes=size;
    std::vector<unsigned char> active(edges.size());
    for (U k=0;k<edges.size();++k) {
        auto [i,j,c]=edges[k];
        const bool yes=eps.denominator<=none
            ? Wide(c)*c*eps.denominator*eps.denominator>=Wide(degree[i])*degree[j]*eps.numerator*eps.numerator
            : eps.certifies_common(c,degree[i],degree[j]);
        if (yes) {
            active[k]=1;
            ++stats.active_edges;
            votes[i]+=size[j];
            votes[j]+=size[i];
        }
    }
    auto core=[&](Id i){return votes[i]>=mu;};
    stats.votes_ms=ms(start);
    start=Clock::now();
    detail::DisjointSet sets(g);
    for (U k=0;k<edges.size();++k) if (active[k]) {
        const auto& e=edges[k];
        if (core(e.u) && core(e.v)) sets.unite(e.u,e.v);
    }
    std::vector<Id> minimum(g,none);
    PscanOnFliResult out;
    for (Id v=0;v<n;++v) if (core(of[v])) {
        auto& label=minimum[sets.find(of[v])];
        if (label==none) {label=v;++out.stats.clusters;}
    }
    stats.connect_ms=ms(start);
    start=Clock::now();
    std::vector<std::vector<Id>> labels(g);
    for (Id i=0;i<g;++i) if (core(i)) labels[i].push_back(minimum[sets.find(i)]);
    for (U k=0;k<edges.size();++k) if (active[k]) {
        auto i=edges[k].u,j=edges[k].v;
        if (core(i)==core(j)) continue;
        if (core(i)) std::swap(i,j);
        labels[i].push_back(labels[j][0]);
    }
    bool unassigned=false;
    for (auto& row:labels) {
        if (row.empty()) unassigned=true;
        if (row.size()>1) {
            std::sort(row.begin(),row.end());
            row.erase(std::unique(row.begin(),row.end()),row.end());
        }
    }
    stats.border_ms=ms(start);
    start=Clock::now();
    struct Two {
        Id first=none,second=none;
        void add(Id x) {
            if (first==none) first=x;
            else if (x!=first && x!=none) second=x;
        }
    };
    std::vector<Two> touched(g);
    if (unassigned && out.stats.clusters>=2) for (U i=0;i<roles.size();) {
        const U count=roles[i++];
        const U end=i+count;
        Two local;
        for (U j=i;j<end && local.second==none;++j) {
            const auto& list=labels[roles[j]];
            if (!list.empty()) local.add(list.front());
            if (list.size()>1) local.add(list[1]);
        }
        if (local.first!=none) for (U j=i;j<end;++j) {
            Id v=roles[j];
            if (!labels[v].empty()) continue;
            touched[v].add(local.first);
            touched[v].add(local.second);
        }
        i=end;
    }
    out.is_core.resize(n);
    out.roles.resize(n);
    out.core_cluster.assign(n,none);
    out.noncore_clusters.resize(n);
    for (Id v=0;v<n;++v) {
        const Id x=of[v];
        if (core(x)) {
            out.is_core[v]=true;
            out.core_cluster[v]=labels[x][0];
            out.roles[v]=PscanVertexRole::Core;
            ++out.stats.core_vertices;
        } else if (!labels[x].empty()) {
            out.noncore_clusters[v]=labels[x];
            out.roles[v]=PscanVertexRole::Border;
            ++out.stats.border_vertices;
        } else if (touched[x].second!=none) {
            out.roles[v]=PscanVertexRole::Hub;
            ++out.stats.hub_vertices;
        } else {
            out.roles[v]=PscanVertexRole::Outlier;
            ++out.stats.outlier_vertices;
        }
    }
    stats.roles_ms=ms(start);
    return out;
}
} // namespace hinscan::a13
