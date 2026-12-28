"""A8 proof model. Complete only the induced pairs of disjoint anchor groups.
Use the no_endpoint A5-1024 verifier on every other pair. No server timings.
"""
from bisect import bisect_left,bisect_right
from collections import Counter,defaultdict
from fractions import Fraction
from heapq import merge,nlargest
from itertools import groupby,repeat

from factor_class_model import Components
from v3a6_bounds import FilterQuery


class GroupQuery(FilterQuery):
    def __init__(self,index,path,epsilon,mu,*,policy="guard",hashes=None):
        if policy not in ("fixed","all","guard","floor","all_floor","component"):
            raise ValueError("unknown group policy")
        super().__init__(index,path,epsilon,mu,variant="A5-1024",hashes=hashes)
        self.floor=mu<=5 and policy in ("floor","all_floor","component")
        self.policy=({"floor":"fixed","all_floor":"all","component":"fixed"}.get(policy,policy)
                     if mu<=5 else "fixed")
        self.domain=None
        if self.floor and policy=="component" and self.n>=mu:
            ds=Components(self.n)
            for row in self.postings:
                for j in row[1:]:
                    ds.join(row[0],j)
                    self.stats["component_joins"]+=1
            self.domain=[ds.size[ds.find(i)] for i in range(self.n)]
        self.group=[None]*self.n
        self.links=[]
        self.known={}
        self.strong=set()
        self.budget=4*self.stats["raw_factors"]

    def evidence(self,i,j,shared):
        return super().evidence(i,j,shared)._replace(x=0,y=0)

    def _decide(self,i,j,phase):
        # Deliberately cheap density control on the same adjacent candidates.
        domain=self.n if self.domain is None else self.domain[i]
        if self.floor and self.degree[i]+self.degree[j]-domain>=self._required(i,j):
            self.stats["floor_hits"]+=1
            self.stats[phase]+=1
            return True
        return super()._decide(i,j,phase)

    def verify_group(self,vertices,base,loss,exceptions,strong,weak,forest):
        """Independent audit hook, unused in the algorithm."""

    def solve(self,w,vertices,ds):
        g=len(vertices)
        s=self.stats
        s["tested_groups"]+=1
        # Every common witness is guaranteed, including the anchor w.
        occur=Counter(t for i in vertices for t in self.witnesses[i])
        common={t for t in occur if occur[t]==g}
        common_cost=sum(self.mass[t] for t in common)
        other_cost=sum(self.lengths[i]-common_cost for i in vertices)
        cost=common_cost+other_cost
        cap=min(self.budget,g*(g-1))
        if self.policy=="guard" and cost>cap:
            s["pre_reject"]+=1
            return
        s["common_read"]+=common_cost
        s["external_read"]+=other_cost
        s["prescan_charge"]+=cost
        self.budget-=cost
        guaranteed=set()
        for t in common:
            guaranteed.update(self.postings[t])
        columns=defaultdict(list)
        for i in vertices:
            extra=set()
            for t in self.witnesses[i]:
                if t not in common:
                    extra.update(self.postings[t])
            extra.difference_update(guaranteed)
            for x in extra:
                columns[x].append(i)
            s["input_support"]+=len(extra)
            if len(guaranteed)+len(extra)!=self.degree[i]:
                raise AssertionError("factored degree mismatch")
        base=len(guaranteed)
        loss=dict.fromkeys(vertices,0)
        exceptions={i:set() for i in vertices}
        pairs=0
        for x,support in columns.items():
            if 2*len(support)>g:
                base+=1
                s["dense_columns"]+=1
                minority=set(vertices).difference(support)
                for i in minority:
                    loss[i]+=1
            else:
                s["small_columns"]+=1
                minority=support
            if len(minority)>=2:
                pairs+=len(minority)*(len(minority)-1)//2
                columns[x]=minority
                for i in minority:
                    exceptions[i].add(x)
        classes=defaultdict(list)
        for i in vertices:
            classes[loss[i]].append(i)  # original order is increasing (degree, ID)
        charge=2*pairs+(self.mu+1)*len(classes)**2
        if self.policy=="guard" and cost+charge>cap:
            s["post_reject"]+=1
            return
        self.budget-=charge
        s["prescan_charge"]+=charge
        s["exception_pairs"]+=pairs
        s["built_groups"]+=1
        s["grouped_vertices"]+=g
        s["degree_saving_bound"]+=(g-1)*common_cost

        q=self.mu-1
        strong=set()
        weak={}
        forest=[]

        def score(a,j):
            # For fixed source loss a, sort by the largest admissible source degree.
            s["class_keys"]+=1
            return Fraction(max(0,base-a-loss[j])**2,self.degree[j])

        def ok(i,j):
            return base-loss[i]-loss[j]>=self._required(i,j)

        def link(i,j):
            if i!=j and ds.join(i,j):
                forest.append((i,j))

        first=[j for row in classes.values() for j in row[:self.mu]]
        for a,group in classes.items():
            # Retain q+1 choices for all sources with the same loss. Self may
            # appear in this list and must be removed before counting votes.
            best=nlargest(self.mu,first,key=lambda j:score(a,j))
            for i in group:
                yes=[j for j in best if j!=i and ok(i,j)]
                if len(yes)>=q:
                    strong.add(i)
                else:
                    weak[i]=yes
        # Count shared exceptions one source at a time. Emit each unordered
        # corrected edge once, only when the background missed it.
        for i in vertices:
            touched=Counter()
            for x in exceptions[i]:
                for j in columns[x]:
                    if i<j:
                        touched[j]+=1
            for j,z in touched.items():
                plain=base-loss[i]-loss[j]
                if not plain<self._required(i,j)<=plain+z:
                    continue
                if i in strong and j in strong:
                    link(i,j)
                for x,y in ((i,j),(j,i)):
                    if x in strong:
                        continue
                    weak[x].append(y)
                    if len(weak[x])==q:
                        strong.add(x)
                        for neighbor in weak.pop(x):
                            if neighbor in strong:
                                link(x,neighbor)

        # Connect the background restricted to the final internal strong set.
        # A class pair has an edge iff its minimum-degree representatives do
        # (for distinct classes). Every nonisolated member can reach one pivot.
        groups={a:[i for i in row if i in strong] for a,row in classes.items()}
        reps=[row[0] for row in groups.values() if row]
        for a,row in groups.items():
            if not row:
                continue
            i=row[0]
            for j in reps:
                if i<j and ok(i,j):
                    link(i,j)
            pivot=max(reps,key=lambda j:score(a,j))
            for x in row:
                if x!=pivot and ok(x,pivot):
                    link(x,pivot)

        self.verify_group(vertices,base,loss,exceptions,strong,weak,forest)
        self.strong.update(strong)
        self.links.extend(forest)
        s["forest_edges"]+=len(forest)
        s["internal_strong"]+=len(strong)
        for i in vertices:
            self.group[i]=w
            self.omitted[i].add(w)
        self.reduced[w]=[i for i in self.postings[w] if self.group[i]!=w]
        for i,row in weak.items():
            self.known[i]=(len(row),g)
            s["weak_stubs"]+=len(row)
            for j in row:
                if j in strong or i<j:
                    self.links.append((i,j))

    def _qualify(self):
        if self.policy=="fixed":
            return super()._qualify()
        self.core=self._seed()
        seeded=set(self.core)
        small=self._initial_noncore()
        ds=Components(self.n)
        groups=defaultdict(list)
        for i,w in enumerate(self.assignment):
            if w is not None:
                groups[w].append(i)
        for w,row in groups.items():
            if len(row)<2:
                continue
            if self.policy=="guard" and (len(row)<self.mu or
                    all(i in self.core or i in small for i in row)):
                continue
            self.solve(w,row,ds)

        self.stats["newly_core"]=len(self.strong-self.core)
        self.core.update(self.strong)
        self.saved=[[] for _ in range(self.n)]
        self.spilled,self.exhausted=set(),set()
        self.boundary=[-1]*self.n
        lower=[1]*self.n
        upper=self.degree.copy()
        decided=self.core | small
        for i,(positive,g) in self.known.items():
            lower[i]+=positive
            upper[i]-=g-1-positive
            if upper[i]<self.mu and i not in decided:
                decided.add(i)
                self.stats["newly_noncore"]+=1
        for i in range(self.n):
            if i in decided:
                continue
            for j in self._stream(i):
                self.boundary[i]=j
                if j<i and self.boundary[j]>=i:
                    self.stats["incoming"]+=1
                    continue
                answer=self._decide(i,j,"qualify")
                if answer:
                    self.saved[i].append(j)
                    if len(self.saved[i])>self.capacity:
                        raise AssertionError("external records overflow")
                for v in (i,j):
                    if v in decided:
                        continue
                    if answer:
                        lower[v]+=1
                    else:
                        upper[v]-=1
                    if lower[v]>=self.mu:
                        self.core.add(v)
                        decided.add(v)
                    elif upper[v]<self.mu:
                        decided.add(v)
                if i in decided:
                    break
            else:
                self.exhausted.add(i)
                decided.add(i)
        self.stats["later_core"]=len((set(self.known)&self.core)-seeded)
        # Feed the separate internal certificates into the two consumers of
        # positive records only AFTER the bounded external scan is finished.
        for i,j in self.links:
            self.saved[i].append(j)

    def merged(self,i):
        if self.group[i] is None:
            yield from super().merged(i)
            return
        streams=[]
        for w in self.witnesses[i]:
            row=self._list(i,w)
            lo,hi=self._window(i,row)
            if lo<hi:
                streams.append(zip(map(row.__getitem__,range(lo,hi)),repeat(w)))
        for j,items in groupby(merge(*streams),key=lambda p:p[0]):
            if i==j:
                continue
            shared=[w for _,w in items]
            self.stats["merge_copies"]+=len(shared)
            if self.group[i]==self.group[j]:
                continue
            p=self.evidence(i,j,shared)
            self.current=p
            yield j,p.lower,p.upper

    def _scan_cores(self,i,phase):
        # Same star/cut tests as BoundsQuery, with a counter for raw items
        # before deduplication (including visits inside an existing component).
        connecting=phase=="connect"
        cut=i if connecting else -1
        if (connecting and i not in self.spilled) or (not connecting and not self.spilled):
            cut=max(cut,self.boundary[i])
        seen=set()
        for w in self.witnesses[i]:
            row=self.reduced_core[w] if w in self.omitted[i] else self.core_lists[w]
            lo,hi=self.window[i]
            start=bisect_left(row,max(lo,i+1) if connecting else lo)
            stop=bisect_left(row,hi,start)
            if connecting:
                start=bisect_right(row,self.star_last[w],start,stop)
            after=bisect_right(row,cut,start,stop)
            self.stats["cut_skipped"]+=after-start
            self.stats[phase+"_items"]+=stop-after
            for pos in range(after,stop):
                j=row[pos]
                if j in seen:
                    continue
                seen.add(j)
                if self.group[i] is None or self.group[i]!=self.group[j]:
                    yield j
