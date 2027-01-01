// A15 work audit. Classify requests before a single full grouped64 reference
// pass. Never replace, write or modify a certificate in this executable.
#include "index/A13Certificate.h"
#include <iomanip>

namespace {
using namespace hinscan::a13;
using Row64=Row<true>;
struct Prep {
    U groups=0,inside=0,cross=0,support=0,fringe_checks=0,fringe_hits=0;
    U inside_or=0,zero_or=0,dense_or=0,dense_add=0,mask_bytes=0;
    U pivot_tests=0,bridge_tests=0,fringe_centers=0,fringe_star_tests=0;
};
struct Action {
    // 1 intra-group, 2 cross with raw common count, 3 positive correction.
    unsigned stage=0;
    Id common=0;
    bool drop=false,big=false;
};
struct BlockWord {Id word,first; U bits;};
struct Group {
    Id w,n,width,head=0;
    U base,folded;
    std::vector<Id> nodes,fringe,support;
    std::vector<BlockWord> fringe_words;
    std::vector<U> extra,keep,z,b,drop,bias;

    Group(Id witness,std::vector<Id> group,const Layout& l,const std::vector<Id>& owner,
          Prep& stat,U& allocated)
        :w(witness),n(Id(group.size())),width((n-1)/64+1),
         base(l.c.f.posting(w).size()),folded(base),nodes(std::move(group)) {
        const auto& c=l.c;
        U votes=0;
        while (head<n && votes<4) votes+=c.size[nodes[head++]];
        for (Id v:c.posting[w]) if (owner[v]!=w) fringe.push_back(v);
        std::sort(fringe.begin(),fringe.end(),[&](Id i,Id j){return l.loc[i]<l.loc[j];});
        for (Id j=0;j<fringe.size();++j) {
            const Id pos=l.loc[fringe[j]];
            if (fringe_words.empty() || fringe_words.back().word!=pos/64)
                fringe_words.push_back({pos/64,j,0});
            fringe_words.back().bits|=U{1}<<(pos%64);
        }
        const U a=U(n)*width,f=fringe.size(),q=f*width;
        const U bytes=8*(2*a+3*q+f);
        check(bytes<= (512ULL<<20)-allocated,"A15 diagnostic masks exceed 512 MiB");
        allocated+=bytes;
        stat.mask_bytes+=bytes;
        ++stat.groups;
        stat.inside+=U(n)*(n-1)/2;
        stat.cross+=n*f;
        extra.resize(a);keep.resize(a);
        z.resize(q);b.resize(q);drop.resize(q);bias.resize(f);
    }

    bool has(const std::vector<U>& bits,Id row,Id i) const {
        return (bits[U(row)*width+i/64]>>(i%64))&1;
    }
    void mark(std::vector<U>& bits,Id row,Id i) {
        bits[U(row)*width+i/64]|=U{1}<<(i%64);
    }
    void link(Id i,Id j) {mark(keep,i,j);mark(keep,j,i);}

    // x is outside P_w. Support = G_w intersect D_x. Inspect the fringe
    // through occupied layout words, even if x has several shared witnesses.
    void add(const Row64& row,Id voters,std::vector<U>& mask,std::vector<Id>& touched,Prep& stat) {
        const U count=support.size();
        stat.support+=count;
        for (Id i:support) {
            if (!mask[i/64]) touched.push_back(i/64);
            mask[i/64]|=U{1}<<(i%64);
        }
        if (count==n) folded+=voters;
        else if (count>1) {
            for (Id i:support) for (Id k:touched) extra[U(i)*width+k]|=mask[k];
            stat.inside_or+=count*touched.size();
        }
        auto visit=[&](const BlockWord& f) {
            U common=f.bits&row.data[f.word];
            while (common) {
                const U low=common&(~common+1);
                const U j=f.first+weight(f.bits&(low-1)),off=j*width;
                ++stat.fringe_hits;
                for (Id k:touched) z[off+k]|=mask[k];
                stat.zero_or+=touched.size();
                if (2*count<=n) {
                    for (Id k:touched) b[off+k]|=mask[k];
                    stat.dense_or+=touched.size();
                } else {
                    bias[j]+=voters;
                    ++stat.dense_add;
                    // Padding is never queried.
                    for (Id k=0;k<width;++k) b[off+k]|=~mask[k];
                    stat.dense_or+=width;
                }
                common&=common-1;
            }
        };
        if (row.active.size()*8<fringe_words.size()) {
            for (Id k:row.active) {
                auto it=std::lower_bound(fringe_words.begin(),fringe_words.end(),k,
                    [&](const BlockWord& p,Id v){++stat.fringe_checks;return p.word<v;});
                if (it!=fringe_words.end() && it->word==k) visit(*it);
            }
        } else {
            stat.fringe_checks+=fringe_words.size();
            for (const auto& f:fringe_words) visit(f);
        }
        for (Id k:touched) mask[k]=0;
        touched.clear();
        support.clear();
    }

    void finish(const Classes& c,Prep& stat) {
        std::vector<Id> tail(n-head),star,blocked;
        std::iota(tail.begin(),tail.end(),head);
        while (tail.size()>1) {
            const Id p=tail.front(),u=nodes[p];
            star.clear();blocked.clear();
            star.push_back(p);
            for (Id i:tail) if (i!=p) {
                ++stat.pivot_tests;
                if (has(extra,p,i)) blocked.push_back(i);
                else {star.push_back(i);link(p,i);}
            }
            for (Id v:blocked) for (Id a:star) {
                ++stat.bridge_tests;
                if (has(extra,v,a)) continue;
                link(v,a);break;
            }
            // Only zero-correction fringe edges are eligible for omission.
            if (star.size()>1) for (Id j=0;j<fringe.size();++j) {
                ++stat.fringe_centers;
                const Id v=fringe[j];
                if (c.degree[u]>c.degree[v] || (c.degree[u]==c.degree[v] && u<v)) continue;
                bool first=true;
                stat.fringe_star_tests+=star.size();
                for (Id i:star) if (!has(z,j,i)) {
                    if (!first) mark(drop,j,i);
                    first=false;
                }
            }
            tail.swap(blocked);
        }
    }
};

struct Plan {
    const Layout& l;
    std::vector<Id> order,rank,owner,group_id,local;
    std::vector<U> cost,cells;
    std::vector<Group> groups;
    std::array<Prep,2> prep{};
    double plan_ms=0,support_ms=0,select_ms=0;
    Id vertex(Id r) const {return order[r];}
    Id position(Id i) const {return rank[i];}
    bool owns(Id i,Id j) const {return i<j;}
    bool prior(Id a,Id b) const {
        auto x=l.c.f.posting(a).size(),y=l.c.f.posting(b).size();
        return x!=y?x>y:a<b;
    }
    explicit Plan(const Layout& layout):l(layout) {
        auto start=Clock::now();
        const auto& c=l.c;
        const auto n=c.size.size();
        rank.resize(n);owner.assign(n,none);local.resize(n);
        cost.resize(n);cells.resize(n);group_id.assign(c.posting.size(),none);
        order.resize(n);
        std::iota(order.begin(),order.end(),0U);
        for (Id i:order) for (Id w:c.factors(i)) {
            if (owner[i]==none || prior(w,owner[i])) owner[i]=w;
            cost[i]+=l.lengths[w];
        }
        // Only the separate group copy may be sorted by degree.
        std::sort(order.begin(),order.end(),[&](Id i,Id j){
            return owner[i]!=owner[j]?owner[i]<owner[j]:i<j;
        });
        U allocated=0,maxwidth=0;
        for (U first=0;first<n;) {
            const Id w=owner[order[first]];
            U end=first+1;
            while (end<n && owner[order[end]]==w) ++end;
            for (U k=first;k<end;++k) rank[order[k]]=Id(k);
            if (w!=none && end-first>1) {
                std::vector<Id> group(order.begin()+first,order.begin()+end);
                std::sort(group.begin(),group.end(),[&](Id i,Id j){
                    return c.degree[i]!=c.degree[j]?c.degree[i]<c.degree[j]:i>j;
                });
                for (Id i=0;i<group.size();++i) local[group[i]]=i;
                group_id[w]=Id(groups.size());
                groups.emplace_back(w,std::move(group),l,owner,prep[end-first>64],allocated);
                maxwidth=std::max<U>(maxwidth,groups.back().width);
            }
            first=end;
        }
        plan_ms=ms(start);
        start=Clock::now();
        std::vector<U> mask(maxwidth);
        std::vector<Id> touched,active,stamp(c.posting.size(),none);
        Row64 row(l.domain());
        Work work;
        for (Id x=0;x<n;++x) {
            row.expand(l,x,work);
            cells[x]=row.active.size();
            for (Id w:c.factors(x)) stamp[w]=x;
            row.each(l,[&](Id i){
                Id w=owner[i];
                if (w==none || stamp[w]==x || group_id[w]==none) return;
                auto& s=groups[group_id[w]].support;
                if (s.empty()) active.push_back(group_id[w]);
                s.push_back(local[i]);
            });
            for (Id k:active) {
                auto& g=groups[k];
                g.add(row,c.size[x],mask,touched,prep[g.n>64]);
            }
            active.clear();
        }
        support_ms=ms(start);
        start=Clock::now();
        for (Group& g:groups) g.finish(c,prep[g.n>64]);
        select_ms=ms(start);
    }

    Action classify(Id i,Id j) const {
        Id a=owner[i],v=owner[j];
        check(a!=none && v!=none,"isolated class in candidate");
        if (a==v) {
            const auto& g=groups.at(group_id[a]);
            const Id u=local[i],k=local[j];
            if (g.has(g.extra,u,k)) return {};
            return {1,Id(g.folded),u>=g.head && k>=g.head && !g.has(g.keep,u,k),g.n>64};
        }
        // The lower priority owner is the only possible claimant.
        if (prior(a,v)) {std::swap(i,j);a=v;}
        if (group_id[a]==none) return {};
        const auto& g=groups[group_id[a]];
        auto it=std::lower_bound(g.fringe.begin(),g.fringe.end(),j,
            [&](Id x,Id y){return l.loc[x]<l.loc[y];});
        if (it==g.fringe.end() || *it!=j) return {};
        const Id col=Id(it-g.fringe.begin()),u=local[i];
        if (!g.has(g.z,col,u)) return {2,Id(g.base),g.has(g.drop,col,u),g.n>64};
        if (!g.has(g.b,col,u)) return {3,Id(g.base+g.bias[col]),false,g.n>64};
        return {};
    }
};

struct Count {
    U resolved=0,omitted=0,overlap=0,probes=0,external=0,local=0,rights=0,items=0;
    U partial=0,partial_items=0;
};
void report(const Layout& l,const Certificate& cert,const fs::path& output) {
    const auto& c=l.c;
    check(c.of==cert.of && c.size==cert.size && c.degree==cert.degree,"certificate classes disagree");
    Plan plan(l);
    for (const auto& e:cert.edges) {
        const auto a=plan.classify(e.u,e.v);
        check(!a.drop && (!a.stage || a.common==e.common),"lost or changed a stored edge");
    }
    Work full;
    full_pass<true>(l,full);
    Batch<true,64> batch(l);
    Work work;
    std::array<Count,7> savings{};
    U ref_rights=0,ref_items=0,ref_probes=0,ref_external=0,ref_local=0,ref_contained=0;
    const auto start=Clock::now();
    for (U first=0;first<c.size.size();first+=64) {
        Id right=none;
        U needed=0;
        std::array<U,7> cleared{};
        auto flush=[&](){
            if (!needed || plan.rank[right]/64==first/64) return;
            ++ref_rights;
            ref_items+=plan.cost[right];
            for (unsigned k=1;k<7;++k) if (cleared[k]==needed) {
                ++savings[k].rights;
                savings[k].items+=plan.cost[right];
            } else if (cleared[k]) {
                ++savings[k].partial;
                savings[k].partial_items+=plan.cost[right];
            }
        };
        batch.run(Id(first),work,nullptr,[&](Id i,Id j,Id common) {
            // grouped64 orients by class ID. Each (source block,right)
            // appears as one contiguous sequence in Batch::run.
            check(i<j && plan.rank[i]/64==first/64,"wrong pair direction");
            if (right!=j) {
                flush();right=j;needed=0;cleared.fill(0);
            }
            const bool shortcut=contained(c.factors(i),c.factors(j));
            const bool local=plan.rank[j]/64==first/64;
            const U bit=U{1}<<(plan.rank[i]%64);
            const U probes=std::min(plan.cells[i],plan.cells[j]);
            if (shortcut) ++ref_contained;
            else {
                needed|=bit;
                ref_probes+=probes;
                if (local) ++ref_local;else ++ref_external;
            }
            const auto a=plan.classify(i,j);
            if (!a.stage) return;
            check(a.common==common,"direct score differs from full intersection");
            for (unsigned shift=a.big?0:3;shift<=3;shift+=3) {
                for (unsigned k=shift+a.stage;k<=shift+3;++k) {
                    auto& s=savings[k];
                    ++s.resolved;
                    s.omitted+=a.drop;
                    if (shortcut) {++s.overlap;continue;}
                    cleared[k]|=bit;
                    s.probes+=probes;
                    if (local) ++s.local;else ++s.external;
                }
            }
        },plan);
        flush();
    }
    check(work.pairs==full.edges2/2 && work.rights==ref_rights && work.right_items==ref_items &&
          work.probes==ref_probes && work.containment==ref_contained &&
          work.local_pairs==ref_local && work.external==ref_external,"grouped64 replay mismatch");
    std::cout<<"algorithm=a15_cross\npath="<<cert.path<<"\nvertices="<<c.of.size()<<"\nclasses="<<c.size.size()
             <<"\nclass_pairs="<<work.pairs<<"\ncommon_sum="<<work.sum_common<<"\nprobes="<<work.probes
             <<"\ncontainment="<<work.containment<<"\nright_builds="<<work.rights
             <<"\nright_items="<<work.right_items<<"\nlocal_pairs="<<work.local_pairs
             <<"\nexternal_pairs="<<work.external<<"\nstored_edges="<<cert.edges.size()
             <<"\nplan_ms="<<plan.plan_ms<<"\nsupport_ms="<<plan.support_ms<<"\nselect_ms="<<plan.select_ms
             <<"\nreference_audit_ms="<<ms(start)<<'\n';
    for (unsigned k=0;k<2;++k) {
        const auto& p=plan.prep[k];
        const std::string prefix=k?"large_":"small_";
        std::cout<<prefix<<"groups="<<p.groups<<'\n'<<prefix<<"inside="<<p.inside<<'\n'
                 <<prefix<<"cross="<<p.cross<<'\n'<<prefix<<"support="<<p.support<<'\n'
                 <<prefix<<"fringe_checks="<<p.fringe_checks<<'\n'<<prefix<<"fringe_hits="<<p.fringe_hits<<'\n'
                 <<prefix<<"inside_or="<<p.inside_or<<'\n'<<prefix<<"zero_or="<<p.zero_or<<'\n'
                 <<prefix<<"dense_or="<<p.dense_or<<'\n'<<prefix<<"dense_add="<<p.dense_add<<'\n'
                 <<prefix<<"mask_bytes="<<p.mask_bytes<<'\n'
                 <<prefix<<"pivot_tests="<<p.pivot_tests<<'\n'<<prefix<<"bridge_tests="<<p.bridge_tests<<'\n'
                 <<prefix<<"fringe_centers="<<p.fringe_centers<<'\n'
                 <<prefix<<"fringe_star_tests="<<p.fringe_star_tests<<'\n';
    }
    check(!fs::exists(output),"use a fresh audit report");
    std::ofstream out(output);
    out.exceptions(std::ios::failbit|std::ios::badbit);
    out<<"scope\tstage\tcovered\tresolved\tomitted\tcontained_overlap\tlocal_pairs\texternal_pairs"
         "\tprobes\tright_builds\tright_items\tsubmissions\tpartial_builds\tpartial_items\n";
    const char* labels[]={"baseline","inside","zero","positive"};
    for (unsigned k=0;k<7;++k) {
        auto s=savings[k];
        const unsigned step=k?1+(k-1)%3:0;
        U covered=0;
        if (k) for (unsigned t=k>3?0:1;t<2;++t)
            covered+=plan.prep[t].inside+(step>1?plan.prep[t].cross:0);
        check(s.resolved<=covered && covered<=work.pairs && s.omitted<=s.resolved &&
              s.resolved==s.overlap+s.local+s.external && s.probes<=work.probes &&
              s.items<=work.right_items && s.rights<=work.rights,"invalid savings");
        out<<(k==0?"base":k<=3?"large":"all")<<'\t'<<labels[step]<<'\t'<<covered<<'\t'
           <<s.resolved<<'\t'<<s.omitted<<'\t'<<s.overlap<<'\t'<<work.local_pairs-s.local<<'\t'
           <<work.external-s.external<<'\t'<<work.probes-s.probes<<'\t'<<work.rights-s.rights
           <<'\t'<<work.right_items-s.items<<'\t'<<work.pairs-s.omitted
           <<'\t'<<s.partial<<'\t'<<s.partial_items<<'\n';
    }
    out.close();
}
} // namespace

int main(int argc,char** argv) {
    try {
        check(argc==5,"usage: diagnose_a15_cross BRI PATH M5_CERT NEW_REPORT");
        std::cout<<std::setprecision(12);
        const auto cert=Certificate::load(argv[3]);
        check(cert.maximum==5 && cert.path==argv[2],"wrong certificate path or capacity");
        const auto graph=hinscan::HinGraph::load_binary(argv[1]);
        const auto path=hinscan::parse_meta_path(graph,argv[2]);
        check(path.size()>=3 && path.size()%2==1 && std::equal(path.begin(),path.end(),path.rbegin()),
              "symmetric path required");
        for (U i=1;i<path.size();++i) check(path[i]!=path[i-1],"cross-type steps required");
        const auto f=hinscan::FactorIndex::build(graph,path);
        const Classes c(f);
        const Layout l(c,Mode::Owner);
        report(l,cert,argv[4]);
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
