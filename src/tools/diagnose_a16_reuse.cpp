// A16: counterfactual cache replay. The unmodified grouped64 kernel
// scores every pair once. No cached rows are used to produce user output.
#include "index/A13Layout.h"
#include <iomanip>
#include <map>

namespace {
using namespace hinscan::a13;
__extension__ using Wide=unsigned __int128;
struct Order {
    std::vector<Id> order,rank;
    explicit Order(const Classes& c):order(c.size.size()),rank(order.size()) {
        std::iota(order.begin(),order.end(),0U);
        std::vector<Id> owner(order.size(),none);
        for (Id i:order) for (Id w:c.factors(i)) {
            Id& v=owner[i];
            if (v==none || c.f.posting(w).size()>c.f.posting(v).size() ||
                (c.f.posting(w).size()==c.f.posting(v).size() && w<v)) v=w;
        }
        std::sort(order.begin(),order.end(),[&](Id a,Id b){
            return owner[a]!=owner[b]?owner[a]<owner[b]:a<b;
        });
        for (Id i=0;i<order.size();++i) rank[order[i]]=i;
    }
    Id vertex(Id r) const {return order[r];}
    Id position(Id i) const {return rank[i];}
    bool owns(Id i,Id j) const {return i<j;}
};

struct Event {
    Id j,block,shortest;
    unsigned char direct,needs;
    bool last;
};
struct Trace {
    std::vector<U> cost;
    std::vector<Id> cells,freq;
    std::vector<Event> requests;
    U domain=0,items=0;
    U bytes(Id j) const {return U(cells[j])*12;}
};

// Count future requests by transposing the ordinary neighborhood relation.
// This planning scan is charged separately and verified against the trace.
Trace collect(const Layout& l) {
    const auto& c=l.c;
    const U n=c.size.size();
    Trace t;
    t.cost.resize(n);
    t.cells.resize(n);
    t.freq.resize(n);
    t.domain=l.domain();
    Order plan(c);
    for (Id j=0;j<n;++j) for (Id w:c.factors(j)) t.cost[j]+=l.lengths[w];
    Work global;
    full_pass<true>(l,global);
    U nr=0,visits=0,tests=0;
    auto start=Clock::now();
    {
        std::vector<Id> stamp((n+63)/64,none);
        Row<true> row(l.domain());
        Work scan;
        for (Id j=0;j<n;++j) {
            row.expand(l,j,scan);
            t.cells[j]=Id(row.active.size());
            row.each(l,[&](Id i){
                ++visits;
                const Id block=plan.rank[i]/64;
                if (i>=j || block==plan.rank[j]/64 || stamp[block]==j) return;
                ++tests;
                if (contained(c.factors(i),c.factors(j))) return;
                stamp[block]=j;
                ++t.freq[j];
                ++nr;
            });
        }
        std::cout<<"profile_scan_items="<<scan.chunks<<"\nprofile_visits="<<visits
                 <<"\nprofile_contains_tests="<<tests<<"\nprofile_ms="<<ms(start)<<'\n';
    }
    check(nr<none,"too many requests for 32-bit trace positions");
    t.requests.reserve(nr);
    start=Clock::now();
    Work work;
    Batch<true,64> batch(l);
    std::vector<Id> freq(n),window(n,none);
    U probes=0,pairs=0,external=0,local=0,contained_count=0,pages=0;
    U rights256=0,items256=0,distinct4=0,items4=0;
    for (U first=0;first<n;first+=64) {
        batch.run(Id(first),work,nullptr,{},plan);
        const Id block=Id(first/64),win=block/4;
        // Page boundaries refer to ALL touched columns, including local
        // and containment-only columns. Do not repack surviving requests.
        for (U a=0;a<batch.touched.size();a+=PAGE) {
            auto before=t.requests.size();
            for (U k=a;k<std::min<U>(a+PAGE,batch.touched.size());++k) {
                const Id j=batch.touched[k];
                Event e{j,block,none,0,0,false};
                batch.wanted[j].each([&](unsigned p) {
                    const Id i=plan.order[first+p];
                    ++pairs;
                    if (contained(c.factors(i),c.factors(j))) {++contained_count;return;}
                    probes+=std::min(t.cells[i],t.cells[j]);
                    e.shortest=std::min(e.shortest,t.cells[i]);
                    e.direct+=t.cells[j]<=t.cells[i];
                    ++e.needs;
                });
                if (!e.needs) continue;
                if (plan.rank[j]/64==block) {local+=e.needs;continue;}
                check(t.cells[j] && t.cells[j]<=t.cost[j],"invalid right row");
                external+=e.needs;
                ++freq[j];
                t.items+=t.cost[j];
                t.requests.push_back(e);
                if (window[j]!=win) {
                    window[j]=win;
                    ++distinct4;items4+=t.cost[j];
                    if (plan.rank[j]/256!=win) {++rights256;items256+=t.cost[j];}
                }
            }
            if (before!=t.requests.size()) {
                ++pages;
                t.requests.back().last=true;
            }
        }
    }
    check(freq==t.freq && work.pairs==pairs && pairs==global.edges2/2 &&
          work.rights==nr && work.right_items==t.items && work.probes==probes &&
          work.containment==contained_count && work.external==external && work.local_pairs==local,
          "grouped64 reference mismatch");
    std::cout<<"algorithm=a16_reuse\nvertices="<<c.of.size()<<"\nclasses="<<n
             <<"\nclass_pairs="<<pairs<<"\ncommon_sum="<<work.sum_common
             <<"\nright_builds="<<nr<<"\nright_items="<<t.items
             <<"\nlocal_pairs="<<local<<"\nexternal_pairs="<<external
             <<"\nprobes="<<probes<<"\ncontainment="<<contained_count
             <<"\nrow_cells="<<global.cells<<"\nnonempty_pages="<<pages
             <<"\nwindow_cold_builds="<<distinct4<<"\nwindow_cold_items="<<items4
             <<"\ngrouped256_builds="<<rights256<<"\ngrouped256_items="<<items256
             <<"\nreference_trace_ms="<<ms(start)<<"\ntrace_bytes="<<sizeof(Event)*nr<<'\n';
    return t;
}

struct Stats {
    U hits=0,saved=0,direct=0,restore=0,restore_words=0,hit_words=0,hit_pairs=0;
    U direct_scan_words=0,inserts=0,insert_words=0,bypass=0,evict=0,discard=0;
    U links=0,peak=0,planned=0,link_pages=0;
    void hit(const Trace& t,const Event& e) {
        ++hits;
        saved+=t.cost[e.j];
        const U z=t.cells[e.j];
        hit_pairs+=e.needs;
        hit_words+=z;
        direct_scan_words+=z*e.direct;
        if (e.shortest<z) {++restore;restore_words+=z;}
        else ++direct;
    }
    void insert(U z) {++inserts;insert_words+=z;}
};

// Fixed blocks of 32 sparse entries (two arrays) and a 32-bit next link.
// Four 32-bit directory fields per class: prev/next, first block, length.
// The simulator stores metadata only, but charges both payload and padding.
struct Lru {
    struct Link {Id prev=none,next=none; bool live=false;};
    const Trace& t;
    std::vector<Link> links;
    U capacity,used=0;
    Id head=none,tail=none;
    Stats s;
    Lru(const Trace& tr,U pool):t(tr),links(tr.cells.size()),capacity(pool) {}
    U blocks(Id j) const {return (U(t.cells[j])+31)/32;}
    void detach(Id j) {
        const auto x=links[j];
        if (x.prev==none) head=x.next;
        else links[x.prev].next=x.next;
        if (x.next==none) tail=x.prev;
        else links[x.next].prev=x.prev;
        links[j].live=false;
        ++s.links;
    }
    void push(Id j) {
        links[j]={tail,none,true};
        if (tail==none) head=j;
        else links[tail].next=j;
        tail=j;
        ++s.links;
    }
    void remove(bool flush) {
        check(head!=none,"empty eviction");
        used-=388*blocks(head);
        detach(head);
        if (flush) ++s.discard;
        else ++s.evict;
    }
    void run(bool limit_window) {
        std::array<Id,PAGE> misses{};
        unsigned count=0;
        Id window=none;
        for (const auto& e:t.requests) {
            if (limit_window && window!=e.block/4) {
                while (head!=none) remove(true);
                window=e.block/4;
            }
            const Id j=e.j;
            if (links[j].live) {
                s.hit(t,e);
                detach(j);
                push(j);
            } else misses[count++]=j;
            if (!e.last) continue;
            // No row referenced by this page may be evicted before its last use.
            for (unsigned k=0;k<count;++k) {
                const Id v=misses[k];
                const U bytes=388*blocks(v);
                if (bytes>capacity) {++s.bypass;continue;}
                while (used+bytes>capacity) remove(false);
                push(v);
                used+=bytes;
                s.insert(t.cells[v]);
                s.link_pages+=blocks(v);
                s.peak=std::max(s.peak,used);
            }
            count=0;
        }
        check(!count && used<=capacity,"unfinished request page");
    }
};

using Ids=std::vector<Id>;
void sort_density(const Trace& t,const Ids& freq,Ids& choices) {
    std::sort(choices.begin(),choices.end(),[&](Id i,Id j) {
        const Wide a=Wide(freq[i]-1)*t.cost[i]*t.cells[j];
        const Wide b=Wide(freq[j]-1)*t.cost[j]*t.cells[i];
        return a!=b?a>b:i<j;
    });
}

Stats fixed_cache(const Trace& t,const Ids& choices,U pool,bool window_oracle) {
    std::vector<unsigned char> state(t.cells.size());
    Stats s;
    U reserved=0,resident=0;
    auto pick=[&](const Ids& ids) {
        reserved=resident=0;
        for (Id j:ids) if (t.bytes(j)<=pool-reserved) {
            state[j]=1;
            reserved+=t.bytes(j);
            ++s.planned;
        }
    };
    auto replay=[&](const Event& e) {
        const Id j=e.j;
        if (!state[j]) ++s.bypass;
        else if (state[j]==2) s.hit(t,e);
        else {
            state[j]=2;
            s.insert(t.cells[j]);
            resident+=t.bytes(j);
            s.peak=std::max(s.peak,resident);
        }
    };
    if (!window_oracle) {
        pick(choices);
        for (const auto& e:t.requests) replay(e);
    } else {
        // Knows all future requests in the current four blocks. Not a measured
        // online policy. Its temporary trace and ranking arrays are diagnostic.
        Ids count(t.cells.size()),repeat;
        for (U begin=0;begin<t.requests.size();) {
            U end=begin;
            repeat.clear();
            while (end<t.requests.size() && t.requests[end].block/4==t.requests[begin].block/4) {
                const Id j=t.requests[end++].j;
                if (++count[j]==2) repeat.push_back(j);
            }
            sort_density(t,count,repeat);
            pick(repeat);
            for (U k=begin;k<end;++k) replay(t.requests[k]);
            for (U k=begin;k<end;++k) {
                const Id j=t.requests[k].j;
                if (state[j] && end<t.requests.size()) ++s.discard;
                state[j]=0;count[j]=0;
            }
            begin=end;
        }
    }
    check(resident==reserved && s.planned==s.inserts,"unused cache reservation");
    return s;
}

struct Gap {Id j,distance;};
struct Bin {U count=0,items=0,bytes=0;};
struct History {
    std::vector<Gap> gaps;
    std::map<std::pair<unsigned,unsigned>,Bin> bins;
    U cold=0,cold_items=0,pages=0;
    static unsigned bucket(U value) {return value?64-__builtin_clzll(value):0;}

    void build(const Trace& t) {
        Ids prev(t.cells.size()),previous_page(t.cells.size());
        std::vector<U> tree(t.requests.size()+1);
        auto add=[&](U i,U size,bool plus) {
            for (;i<tree.size();i+=i&-i) {
                if (plus) tree[i]+=size;else tree[i]-=size;
            }
        };
        auto sum=[&](U i) {
            U total=0;
            for (;i;i-=i&-i) total+=tree[i];
            return total;
        };
        U active=0;
        gaps.reserve(t.requests.size());
        for (Id at=1;at<=t.requests.size();++at) {
            const Id j=t.requests[at-1].j,p=prev[j];
            if (!p) {++cold;cold_items+=t.cost[j];active+=t.bytes(j);}
            else {
                // Fenwick tree stores only the most recent occurrence of
                // each row. Exclude the target itself from the distance.
                const U other=active-sum(p);
                auto& bin=bins[{bucket(at-p),bucket(other)}];
                ++bin.count;bin.items+=t.cost[j];bin.bytes+=other;
                check(pages>previous_page[j],"duplicate target in page");
                gaps.push_back({j,Id(pages-previous_page[j])});
                add(p,t.bytes(j),false);
            }
            add(at,t.bytes(j),true);
            prev[j]=at;
            previous_page[j]=Id(pages);
            if (t.requests[at-1].last) ++pages;
        }
    }

    void sort_gaps(const Trace& t) {
        std::sort(gaps.begin(),gaps.end(),[&](const Gap& a,const Gap& b){
            return Wide(t.cost[a.j])*t.cells[b.j]*b.distance >
                   Wide(t.cost[b.j])*t.cells[a.j]*a.distance;
        });
    }

    // Between nonempty pages the sum of all resident sizes is at most
    // pool. Fractional knapsack relaxes these separate capacity constraints.
    U page_bound(const Trace& t,U pool) const {
        if (gaps.empty()) return 0;
        Wide budget=Wide(pool)*(pages-1);
        U gain=0;
        for (auto x:gaps) {
            const Wide space=Wide(t.bytes(x.j))*x.distance;
            if (space>budget) {
                gain+=U(Wide(t.cost[x.j])*budget/space);
                break;
            }
            gain+=t.cost[x.j];
            budget-=space;
        }
        return gain;
    }
};

Trace load_trace(const fs::path& bri,const std::string& name) {
    auto make=[&](){
        const auto graph=hinscan::HinGraph::load_binary(bri);
        auto path=hinscan::parse_meta_path(graph,name);
        check(path.size()>=3 && path.size()%2==1 && std::equal(path.begin(),path.end(),path.rbegin()),
              "symmetric path required");
        for (U i=1;i<path.size();++i) check(path[i]!=path[i-1],"cross-type steps required");
        return hinscan::FactorIndex::build(graph,path);
    };
    const auto f=make();
    const Classes c(f);
    const Layout layout(c,Mode::Owner);
    return collect(layout);
}

void diagnose(const Trace& t,const fs::path& dir,const std::vector<U>& budgets) {
    History h;
    auto start=Clock::now();
    h.build(t);
    h.sort_gaps(t);
    std::cout<<"cold_builds="<<h.cold<<"\ncold_items="<<h.cold_items
             <<"\nhistory_ms="<<ms(start)<<"\npages="<<h.pages<<'\n';
    const auto n=t.cells.size();
    start=Clock::now();
    Ids choices;
    for (Id j=0;j<n;++j) if (t.freq[j]>1) choices.push_back(j);
    sort_density(t,t.freq,choices);
    std::cout<<"density_sort_ms="<<ms(start)<<"\nrepeat_rows="<<choices.size()<<'\n';
    std::ofstream hist(dir/"distance.tsv"),out(dir/"reuse.tsv");
    hist.exceptions(std::ios::failbit|std::ios::badbit);
    out.exceptions(std::ios::failbit|std::ios::badbit);
    hist<<"gap_bits\tother_byte_bits\trequests\titems\tother_bytes_sum\n";
    for (const auto& p:h.bins)
        hist<<p.first.first<<'\t'<<p.first.second<<'\t'<<p.second.count<<'\t'<<p.second.items
            <<'\t'<<p.second.bytes<<'\n';
    hist.close();
    out<<"policy\tbudget\tdirectory\tpool\tpeak_payload\tbound_items\thits\tsaved_items"
          "\tdirect_hits\trestore_hits\trestore_words\tclear_words\thit_words\thit_pairs"
          "\tdirect_scan_words\tinserts\tinsert_words\tbypass\tevictions\twindow_discards"
          "\tlist_updates\tslab_allocations\tplanned\tsimulation_ms\n";
    auto emit=[&](const std::string& label,U budget,U directory,U bound,const Stats& s,double elapsed) {
        check(directory+s.peak<=budget && s.saved<=bound && bound<=t.items &&
              s.hits+s.inserts+s.bypass==t.requests.size() && s.hits+s.bypass<=t.requests.size() &&
              s.hits==s.direct+s.restore && s.restore_words<=s.hit_words &&
              s.hit_words<=s.saved && s.evict+s.discard<=s.inserts,"bad replay totals");
        out<<label<<'\t'<<budget<<'\t'<<directory<<'\t'<<budget-directory<<'\t'<<s.peak
           <<'\t'<<bound<<'\t'<<s.hits<<'\t'<<s.saved<<'\t'<<s.direct<<'\t'<<s.restore
           <<'\t'<<s.restore_words<<'\t'<<s.restore_words<<'\t'<<s.hit_words<<'\t'<<s.hit_pairs
           <<'\t'<<s.direct_scan_words<<'\t'<<s.inserts<<'\t'<<s.insert_words<<'\t'<<s.bypass
           <<'\t'<<s.evict<<'\t'<<s.discard<<'\t'<<s.links<<'\t'<<s.link_pages
           <<'\t'<<s.planned<<'\t'<<elapsed<<'\n';
    };
    Stats base;
    base.bypass=t.requests.size();
    emit("baseline",0,0,0,base,0);
    for (U budget:budgets) {
        check(16*n<=budget,"budget smaller than LRU directory");
        const U dynamic=budget-16*n,fixed=budget-8*n;
        const U upper=h.page_bound(t,dynamic),upper_fixed=h.page_bound(t,fixed);
        for (bool window:{true,false}) {
            start=Clock::now();
            Lru lru(t,dynamic);
            lru.run(window);
            emit(window?"window4":"lru",budget,16*n,upper,lru.s,ms(start));
        }
        for (bool oracle:{false,true}) {
            start=Clock::now();
            auto s=fixed_cache(t,choices,fixed,oracle);
            emit(oracle?"window4_future":"density",budget,8*n,upper_fixed,s,ms(start));
        }
    }
    out.close();
}
} // namespace

int main(int argc,char** argv) {
    try {
        check(argc>=4,"usage: diagnose_a16_reuse BRI PATH REPORT_DIR [budget_bytes ...]");
        fs::path dir=argv[3];
        check(!fs::exists(dir/"reuse.tsv") && !fs::exists(dir/"distance.tsv"),"choose a fresh output");
        std::vector<U> budgets;
        for (int i=4;i<argc;++i) {
            std::string s=argv[i];
            check(!s.empty() && s.find_first_not_of("0123456789")==std::string::npos,"invalid budget");
            U b=std::stoull(s);
            check(b && b<=(1ULL<<30) && (budgets.empty() || budgets.back()<b),"invalid budget order or size");
            budgets.push_back(b);
        }
        if (budgets.empty()) budgets={16ULL<<20,32ULL<<20,64ULL<<20};
        fs::create_directories(dir);
        std::cout<<std::setprecision(12)<<"path="<<argv[2]<<'\n';
        auto trace=load_trace(argv[1],argv[2]);
        diagnose(trace,dir,budgets);
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
