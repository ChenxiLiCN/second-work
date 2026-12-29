"""A11 proof model: count votes in a source's induced neighborhood.
Only a single source's incidence counts are live at a time. Unweighted vertices.
"""
from collections import Counter,defaultdict
from heapq import nsmallest
from typing import NamedTuple

from v3a9_overlap import OverlapQuery


class Certificate(NamedTuple):
    kind: str
    known: tuple
    complete: bool


def sufficient_edges(costs,need):
    # Minimum residual edge budget necessary for 'need' more positive vertices.
    # costs[g] is the sorted list of still possible deficits for class g.
    flat=nsmallest(need,(x for row in costs for x in row))
    if len(flat)<need:
        return None
    adjusted=nsmallest(need,(x+k for row in costs for k,x in enumerate(row)))
    return max(flat[-1],(sum(flat)+1)//2,sum(adjusted)-need*(need-1)//2)


def classify(q,u,tight=False,*,on_partial=None):
    stats=q.stats
    stats["opened"]+=1
    target=q.mu-1
    source=set(q.witnesses[u])
    # The local bit position refers to a witness, not to a vertex.
    masks=defaultdict(int)
    for k,w in enumerate(q.witnesses[u]):
        stats["source_reads"]+=len(q.postings[w])
        for x in q.postings[w]:
            if x!=u:
                masks[x]|=1<<k
    assert len(masks)+1==q.degree[u]
    groups=defaultdict(list)
    for x,key in masks.items():
        groups[key].append(x)
    stats["local_classes"]+=len(groups)
    lo,hi=q.window[u]
    known=[]
    costs={}
    pending=[] if on_partial is not None else None

    def partial(kind,counts=None,capacities=None):
        result=Certificate(kind,tuple(known),False)
        if on_partial is not None:
            on_partial(u,result,pending,groups,counts,capacities)
        return result

    for key,row in groups.items():
        # Exactly the source plus all classes sharing a source witness.
        base=1+sum(len(xs) for other,xs in groups.items() if key&other)
        stats["class_tests"]+=len(groups)
        deficits=[]
        for v in row:
            if lo<=v<hi:
                stats["thresholds"]+=1
                gap=q._required(u,v)-base
                if gap<=0:
                    known.append(v)
                    if len(known)==target:
                        return Certificate("core",tuple(known),False)
                else:
                    deficits.append(gap)
                    if pending is not None:
                        pending.append((v,key,gap))
        if deficits:
            costs[key]=nsmallest(target,deficits)
    need=target-len(known)
    if sum(map(len,costs.values()))<need:
        return partial("window") if costs else Certificate("window",tuple(known),True)

    # All neighbors, including those outside the degree window, may supply
    # common members. Never drop them from the column counts.
    counts=defaultdict(Counter)
    for x,key in masks.items():
        stats["reverse_reads"]+=len(q.witnesses[x])
        for w in q.witnesses[x]:
            if w not in source:
                counts[w][key]+=1
    capacities={g:[0]*min(len(row),need) for g,row in costs.items()}
    twice=0
    for freq in counts.values():
        if len(freq)<2:
            continue
        total=sum(freq.values())
        for g,num in freq.items():
            if tight:
                outside=sum(n for h,n in freq.items() if not (g&h))
                stats["overlap_tests"]+=len(freq)
            else:
                outside=total-num
            twice+=num*outside
            if g in capacities:
                for j in range(len(capacities[g])):
                    capacities[g][j]+=min(j+1,num)*outside
                    stats["capacity_updates"]+=1
    assert twice%2==0
    edges=twice//2
    possible=[]
    for g,limits in capacities.items():
        subtotal=0
        take=0
        for d,limit in zip(costs[g],limits):
            subtotal+=d
            if subtotal>limit:
                break
            take+=1
        if take:
            possible.append(costs[g][:take])
    if not possible:
        return Certificate("complete",tuple(known),True)
    floor=sufficient_edges(possible,need)
    if floor is None:
        return partial("capacity",counts,capacities)
    if floor>edges:
        return partial("edges",counts,capacities)
    return Certificate("open",tuple(known),False)


SEEDS=("short","packed","floor","combined")


def prefix_seed(q,u,packed):
    """Read at most mu compatible entries per source witness, including self.
    A sampled candidate can miss shared witnesses. All evidence is one-sided.
    """
    stats=q.stats
    stats["opened"]+=1
    target=q.mu-1
    if target>4:
        return Certificate("open",(),False)
    selected=defaultdict(list)
    for w in q.witnesses[u]:
        row=q.postings[w]
        start,end=q._window(u,row)
        taken=0
        for pos in range(start,end):
            stats["sample_reads"]+=1
            v=row[pos]
            if v==u:
                continue
            selected[v].append(w)
            taken+=1
            if taken==target:
                break
    total=q.lengths[u]-len(q.witnesses[u])
    known=[]
    pending=[]
    for v,links in selected.items():
        stats["thresholds"]+=1
        demand=q._required(u,v)
        mass=sum(q.mass[w]-1 for w in links)
        lower=max(max(q.mass[w] for w in links),q.degree[u]-(total-mass))
        if q.policy in ("floor","combined"):
            lower=max(lower,q.degree[u]+q.degree[v]-q.n)
        if lower>=demand:
            known.append(v)
            if len(known)==target:
                stats["cheap_core"]+=1
                return Certificate("core",tuple(known),False)
        elif packed and mass+1>=demand:
            # Upper bound on the sampled union only, not on true similarity.
            pending.append((demand-lower,v,demand,links))
    if len(known)+len(pending)<target:
        return Certificate("open",tuple(known),False)
    batch=nsmallest(64,pending)
    labels=defaultdict(int)
    for k,(_,v,demand,links) in enumerate(batch):
        for w in links:
            labels[w]|=1<<k
    flags=defaultdict(int)
    stats["packed_rows"]+=1
    for w,mask in labels.items():
        stats["pack_reads"]+=q.mass[w]
        for x in q.postings[w]:
            flags[x]|=mask
    planes=[]
    for word in flags.values():
        k=0
        while word:
            if k==len(planes):
                planes.append(0)
            planes[k],word=planes[k]^word,planes[k]&word
            k+=1
        stats["carry_steps"]+=k
    for k,(_,v,demand,links) in enumerate(batch):
        amount=sum(((p>>k)&1)<<j for j,p in enumerate(planes))
        if amount>=demand:
            known.append(v)
            if len(known)==target:
                return Certificate("core",tuple(known),False)
    return Certificate("open",tuple(known),False)


class RowQuery(OverlapQuery):
    """Static prepass followed by the unchanged ordered scan on pending rows."""
    def __init__(self,*args,method="fixed",**kwargs):
        if method not in ("fixed","identity","recover","tight",*SEEDS):
            raise ValueError(method)
        super().__init__(*args,mode9="fixed",**kwargs)
        self.policy=method
        self.certificates={}
        self.finished={}
        self.positive_edges={}

    def _seed(self):
        core=super()._seed()
        if self.policy!="fixed":
            for u in range(self.n):
                if u in core or self.degree[u]<self.mu:
                    continue
                if self.policy in SEEDS:
                    cert=prefix_seed(self,u,self.policy in ("packed","combined"))
                else:
                    cert=classify(self,u,self.policy=="tight")
                self.certificates[u]=cert
                self.stats["cert_"+cert.kind]+=1
                if cert.kind=="core":
                    core.add(u)
                    if self.policy in SEEDS:
                        self.positive_edges[u]=cert.known
                if cert.complete and self.policy!="identity":
                    self.finished[u]=cert.known
        return core

    def _initial_noncore(self):
        return super()._initial_noncore()|{
            u for u,c in self.certificates.items() if c.kind not in ("core","open")}

    def _decide(self,i,j,phase):
        if phase=="qualify" and i in self.positive_edges.get(j,()):
            self.stats["lookup"]+=1
            return True
        if phase=="qualify" and j in self.finished:
            self.stats["lookup"]+=1
            return i in self.finished[j]
        return super()._decide(i,j,phase)

    def _qualify(self):
        super()._qualify()
        # Only complete, certified noncores may skip the membership scan.
        # Never overwrite a processed row or turn a mere vote upper bound
        # into a claim that all adjacent pairs have been examined.
        for u,neighbors in self.finished.items():
            assert u not in self.core and self.boundary[u]==-1 and not self.saved[u]
            assert len(neighbors)<=self.mu-2
            self.saved[u]=list(neighbors)
            self.exhausted.add(u)
        for u,neighbors in self.positive_edges.items():
            assert u in self.core and self.boundary[u]==-1 and not self.saved[u]
            self.saved[u]=list(neighbors)
