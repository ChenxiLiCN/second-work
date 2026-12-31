#include "index/A13Certificate.h"
#include "scan/ScanCommon.h"

namespace hinscan::a13 {
namespace {
__extension__ using Wide=unsigned __int128;
struct Link {Id v,common;};

// At most M-1 directed links per row, plus one residual spanning forest.
// The scorer delivers every unordered adjacent class pair exactly once.
class Builder {
    const Classes& c;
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
    Builder(const Classes& graph,Id m,BuildStats& s)
        :c(graph),maximum(m),stats(s),tops(c.size.size()),votes(c.size.begin(),c.size.end()) {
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

template<bool Packed>
void score(const Layout& l,Builder& builder,BuildStats& stats,U pair_limit) {
    Work total;
    auto start=Clock::now();
    full_pass<Packed>(l,total);
    stats.degrees_ms=ms(start);
    check(!pair_limit || total.edges2/2<=pair_limit,"class pair limit exceeded");
    Work work;
    start=Clock::now();
    Batch<Packed> batch(l);
    for (U i=0;i<l.c.size.size();i+=WIDTH)
        batch.run(Id(i),work,nullptr,[&](Id u,Id v,Id common){builder.submit(u,v,common);});
    stats.scoring_ms=ms(start)-stats.forest_ms;
    check(work.pairs==total.edges2/2,"class edge count mismatch");
    stats.pairs=work.pairs;
    stats.probes=work.probes;
    stats.rights=work.rights;
    stats.containment=work.containment;
}
} // namespace

Certificate Certificate::build(const FactorIndex& f,const std::string& name,Id maximum,
                               Mode mode,BuildStats& stats,U pair_limit) {
    check(maximum>=2,"M must include self and be at least 2");
    stats={};
    auto start=Clock::now();
    Classes c(f);
    stats.classes=c.size.size();
    stats.original_edges=f.stats().exact_projected_edges;
    stats.classes_ms=ms(start);
    Certificate output;
    output.path=name;
    output.maximum=maximum;
    {
        Builder builder(c,maximum,stats);
        {
            start=Clock::now();
            Layout layout(c,mode);
            stats.layout_ms=ms(start);
            if (mode==Mode::Raw) score<false>(layout,builder,stats,pair_limit);
            else score<true>(layout,builder,stats,pair_limit);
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

PscanOnFliResult Certificate::query(const SimilarityThreshold& eps,Id mu,QueryStats& stats) const {
    check(mu>=2 && mu<=maximum,"mu outside certificate range");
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
