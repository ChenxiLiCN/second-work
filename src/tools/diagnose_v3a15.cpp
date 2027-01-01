// Read-only A15 group diagnostics on a complete A14 M=5 certificate.
#include "index/A13Certificate.h"
#include <iomanip>

namespace {
using namespace hinscan::a13;
U pairs(U n) {return n ? n*(n-1)/2 : 0;}

struct Group {
    Id first=0,n=0,head=0;
    U offset=0,width=0;
    U mass=0,base=0,raw_l=0,raw_j=0,raw_jt=0,l=0,j=0,jt=0,common=0;
    U exceptions=0,tail_exceptions=0,star=0,bridges=0,stored=0;
    std::vector<Id> support;

    U at(Id i,Id k) const {return offset+i*width+k/64;}
    bool marked(const std::vector<U>& bits,Id i,Id k) const {
        return (bits[at(i,k)]>>(k%64))&1;
    }
    void mark(std::vector<U>& bits,Id i,Id k) const {
        bits[at(i,k)]|=U{1}<<(k%64);
        bits[at(k,i)]|=U{1}<<(i%64);
    }

    // support = D_x intersect G, obtained by transposing the symmetric
    // neighborhood relation. The diagonal is ignored when counting edges.
    void contribute(Id voters,bool in_owner,std::vector<U>& bits,
                    std::vector<U>& mask,std::vector<Id>& touched) {
        const U count=support.size();
        check(count<=n && (!in_owner || count==n),"bad group support");
        common+=pairs(count)*voters;
        if (!in_owner) {
            U tail=0;
            for (Id i:support) tail+=i>=head;
            raw_l+=count;
            raw_j+=pairs(count);
            raw_jt+=pairs(tail);
            if (count<n) {
                l+=count;
                j+=pairs(count);
                jt+=pairs(tail);
            }
        }
        if (count==n) base+=voters;
        else if (count>=2) {
            // OR only nonempty words. Multiple shared x count once in X,
            // but all of them are charged to the correction work J.
            for (Id i:support) {
                if (!mask[i/64]) touched.push_back(i/64);
                mask[i/64]|=U{1}<<(i%64);
            }
            for (Id i:support) {
                auto row=bits.data()+offset+i*width;
                for (Id k:touched) row[k]|=mask[k];
            }
            for (Id k:touched) mask[k]=0;
            touched.clear();
        }
        support.clear();
    }

    void select(std::vector<U>& bits) {
        // Count before reusing the bit matrix for ordinary retained edges.
        for (Id i=0;i<n;++i) for (Id k=i+1;k<n;++k) if (marked(bits,i,k)) {
            ++exceptions;
            tail_exceptions+=i>=head;
        }
        std::vector<Id> tail(n-head),leaves,blocked;
        std::iota(tail.begin(),tail.end(),head);
        while (tail.size()>1) {
            const Id p=tail.front();
            leaves.clear();
            blocked.clear();
            for (Id i:tail) if (i!=p) {
                if (marked(bits,p,i)) blocked.push_back(i);
                else {
                    leaves.push_back(i);
                    mark(bits,p,i);
                    ++star;
                }
            }
            for (Id v:blocked) for (Id i:leaves) if (!marked(bits,v,i)) {
                mark(bits,v,i);
                ++bridges;
                break;
            }
            // All newly marked ordinary edges touch a vertex removed now.
            tail.swap(blocked);
        }
    }
};

void diagnose(const Certificate& cert,const std::string& file) {
    const auto g=cert.size.size();
    const auto& data=cert.roles;
    std::vector<U> start,mass;
    std::vector<Id> owner(g,none),rank(g),order(g);
    std::vector<std::vector<Id>> inverse(g);
    for (U k=0;k<data.size();) {
        check(start.size()<none,"too many postings");
        const Id w=Id(start.size());
        const U end=k+1+data[k];
        start.push_back(k);
        U total=0;
        for (U j=k+1;j<end;++j) total+=cert.size[data[j]];
        mass.push_back(total);
        for (++k;k<end;++k) {
            const Id i=data[k];
            inverse[i].push_back(w);
            // Retained posting order breaks ties exactly as in SourceOrder.
            // An omitted singleton weighs size[i], less than any shared list.
            if (owner[i]==none || total>mass[owner[i]]) owner[i]=w;
        }
    }
    std::iota(order.begin(),order.end(),0U);
    std::sort(order.begin(),order.end(),[&](Id i,Id k){
        if (owner[i]!=owner[k]) return owner[i]<owner[k];
        return cert.degree[i]!=cert.degree[k]?cert.degree[i]<cert.degree[k]:i>k;
    });
    std::vector<Id> group_of_post(start.size(),none);
    std::vector<Group> groups;
    U singles=0,words=0,max_width=0;
    for (U first=0;first<g;) {
        const Id w=owner[order[first]];
        U end=first+1;
        if (w!=none) while (end<g && owner[order[end]]==w) ++end;
        if (end==first+1) ++singles;
        else {
            group_of_post[w]=Id(groups.size());
            groups.emplace_back();
            Group& a=groups.back();
            a.first=Id(first);
            a.n=Id(end-first);
            a.mass=mass[w];
            a.offset=words;
            a.width=(U(a.n)+63)/64;
            max_width=std::max(max_width,a.width);
            words+=a.n*a.width;
            U votes=0;
            for (U i=first;i<end;++i) {
                rank[order[i]]=Id(i-first);
                if (votes<cert.maximum-1) {
                    votes+=cert.size[order[i]];
                    ++a.head;
                }
            }
        }
        first=end;
    }
    // Sum n^2 = 2 sum K + sum n. Bound the diagnostic workspace even
    // for custom inputs. The production candidate generator needs no matrix.
    check(words<=((512ULL<<20)/sizeof(U)),"diagnostic bit matrices exceed 512 MiB");
    std::vector<U> bits(words),mask(max_width);
    std::vector<Id> seen(g,none),in_owner(start.size(),none),active,touched;
    auto group_id=[&](Id i){return owner[i]==none?none:group_of_post[owner[i]];};
    U twice=0,reads=0;
    for (Id x=0;x<g;++x) {
        U degree=0;
        auto visit=[&](Id i) {
            if (seen[i]==x) return;
            seen[i]=x;
            degree+=cert.size[i];
            ++twice;
            const Id a=group_id(i);
            if (a==none) return;
            auto& list=groups[a].support;
            if (list.empty()) active.push_back(a);
            list.push_back(rank[i]);
        };
        visit(x);
        for (Id w:inverse[x]) {
            in_owner[w]=x;
            const U k=start[w],end=k+1+data[k];
            reads+=data[k];
            for (U j=k+1;j<end;++j) visit(data[j]);
        }
        check(degree==cert.degree[x],"closed degree mismatch");
        for (Id id:active) {
            Group& a=groups[id];
            a.contribute(cert.size[x],in_owner[owner[order[a.first]]]==x,bits,mask,touched);
        }
        active.clear();
    }
    check(twice>=g && (twice-g)%2==0,"invalid adjacency");
    for (Group& a:groups) a.select(bits);
    U cross_stored=0;
    for (auto edge:cert.edges) {
        const Id a=group_id(edge.u);
        if (a==none || a!=group_id(edge.v)) {++cross_stored;continue;}
        auto& group=groups[a];
        const Id i=rank[edge.u],j=rank[edge.v];
        check(i<group.head || j<group.head || group.marked(bits,i,j),
              "candidate filter missed a stored edge");
        ++group.stored;
    }

    check(!fs::exists(file),"choose a new group report");
    std::ofstream out(file);
    out.exceptions(std::ios::failbit|std::ios::badbit);
    out<<"posting\tn\thead\towner_mass\tbase_mass\tpairs\ttail_pairs"
         "\traw_l\traw_j\traw_jt\tl\tj\tjt\tx\txt\tstar\tbridges"
         "\tguaranteed\tomitted\tstored\tcommon_sum\n";
    U inside=0,omitted=0,guaranteed=0;
    for (const Group& a:groups) {
        const U total=pairs(a.n),tail=a.n-a.head,k=pairs(tail);
        const U tree=tail?tail-1:0;
        const U lower=k-std::min(k,tree+2*a.jt);
        const U keep=a.tail_exceptions+a.star+a.bridges;
        check(a.base>=a.mass && keep<=k && k-keep>=lower && a.stored<=total-k+keep,
              "inconsistent A15 counts");
        inside+=total;
        omitted+=k-keep;
        guaranteed+=lower;
        out<<owner[order[a.first]]<<'\t'<<a.n<<'\t'<<a.head<<'\t'<<a.mass<<'\t'<<a.base
           <<'\t'<<total<<'\t'<<k<<'\t'<<a.raw_l<<'\t'<<a.raw_j<<'\t'<<a.raw_jt
           <<'\t'<<a.l<<'\t'<<a.j<<'\t'<<a.jt<<'\t'<<a.exceptions<<'\t'<<a.tail_exceptions
           <<'\t'<<a.star<<'\t'<<a.bridges<<'\t'<<lower<<'\t'<<k-keep<<'\t'<<a.stored
           <<'\t'<<a.common<<'\n';
    }
    out.close();
    std::cout<<"algorithm=a15_groups\npath="<<cert.path<<"\nmaximum="<<cert.maximum
             <<"\nvertices="<<cert.of.size()<<"\nclasses="<<g<<"\nclass_pairs="<<(twice-g)/2
             <<"\nstored_edges="<<cert.edges.size()<<"\ncross_stored="<<cross_stored
             <<"\nsingletons="<<singles<<"\ngroups="<<groups.size()<<"\ninside="<<inside
             <<"\nomitted="<<omitted<<"\nguaranteed="<<guaranteed<<"\nposting_reads="<<reads
             <<"\nmatrix_bytes="<<words*sizeof(U)<<'\n';
}
} // namespace

int main(int argc,char** argv) {
    try {
        check(argc==3,"usage: diagnose_v3a15 M5_FILE NEW_GROUPS_TSV");
        const auto begin=Clock::now();
        const auto cert=Certificate::load(argv[1]);
        check(cert.maximum==5,"expected M=5");
        diagnose(cert,argv[2]);
        std::cout<<std::setprecision(12)<<"diagnostic_ms="<<ms(begin)<<'\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
