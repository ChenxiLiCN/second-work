"""A11 residual lists. Local mathematical model; no C++ scheduler hooks."""
from collections import Counter,defaultdict
from typing import NamedTuple

from v3a11_votes import classify, RowQuery


class Summary(NamedTuple):
    known: tuple
    # None: no negative information. Empty tuple: all positives are known.
    uncertain: tuple | None


def cell_bounds(q,v,g,groups,counts,stats):
    """Count the union within each *disjoint* local class, never across classes."""
    parts=defaultdict(list)
    for w in q.witnesses[v]:
        stats["extra_incidences"]+=1
        for h,n in counts.get(w,{}).items():
            stats["cell_checks"]+=1
            if not g&h:
                parts[h].append(n)
    lower=sum(max(sizes) for sizes in parts.values())
    upper=sum(min(len(groups[h]),sum(sizes)) for h,sizes in parts.items())
    return lower,upper


def make_summary(q,cert,u,pending,groups,counts,capacities,method,stats):
    known=list(cert.known)
    uncertain=[]
    stats["partial"]+=1
    stats["raw_ids"]+=len(pending)
    for v,g,delta in pending:
        if capacities is not None and delta>capacities[g][0]:
            stats["group_no"]+=1
            continue
        if method in ("mask","both") and q.use_filter:
            stats["extra_masks"]+=1
            if q.bound(u,v,g.bit_count())<q._required(u,v):
                stats["mask_no"]+=1
                continue
        # Window-only certificates never pay to construct missing counters.
        if method in ("cell","both") and counts is not None:
            low,high=cell_bounds(q,v,g,groups,counts,stats)
            assert 0<=low<=high<=capacities[g][0]
            if low>=delta:
                stats["cell_yes"]+=1
                known.append(v)
                continue
            if high<delta:
                stats["cell_no"]+=1
                continue
        uncertain.append(v)
    assert len(known)<=q.mu-2
    # Once all possible positive slots have been filled, every other ID is negative.
    if len(known)==q.mu-2:
        stats["saturated_ids"]+=len(uncertain)
        uncertain=[]
    stats["retained_before_cap"]+=len(uncertain)
    stats["new_complete"]+=not uncertain
    stats["at_most4"]+=len(uncertain)<=4
    stats["at_most8"]+=len(uncertain)<=8
    return Summary(tuple(known),tuple(sorted(uncertain)))


METHODS=("group","mask","cell","both")


def prepass(q):
    """Share a single evidence computation between offline comparison arms.
    The operation totals for each arm charge the full prepass independently.
    """
    certs={}
    summaries={name:{} for name in METHODS}
    work={name:Counter() for name in METHODS}
    def collect(u,cert,pending,groups,counts,capacities):
        for name in METHODS:
            summaries[name][u]=make_summary(q,cert,u,pending,groups,counts,
                                           capacities,name,work[name])
    if q.n>=q.mu:
        seed=q._seed()
        for u in range(q.n):
            if u not in seed and q.degree[u]>=q.mu:
                certs[u]=classify(q,u,on_partial=collect)
    return certs,summaries,work


class ResidualQuery(RowQuery):
    """Only a recognized non-core can use an exclusion list. No synthetic cut."""
    def __init__(self,*args,certs,records,limit,**kwargs):
        super().__init__(*args,method="fixed",**kwargs)
        self.precomputed=certs
        self.records=records
        self.limit=limit
        self.deferred={}

    def _seed(self):
        core=super()._seed()
        self.certificates=self.precomputed
        for u,cert in self.certificates.items():
            if cert.kind=="open":
                continue
            if cert.kind=="core":
                core.add(u)
                # A positive seed is not an assertion that the row is complete.
                self.positive_edges[u]=cert.known
                self.stats["core_edges"]+=len(cert.known)
            elif cert.complete:
                self.finished[u]=cert.known
            else:
                row=self.records.get(u,Summary(cert.known,None))
                if row.uncertain is not None:
                    if self.limit is not None and len(row.uncertain)>self.limit:
                        # Forget ALL negative evidence, never truncate the list.
                        self.stats["overflow"]+=1
                        row=Summary(row.known,None)
                    else:
                        self.stats["retained"]+=len(row.uncertain)
                self.deferred[u]=row
        return core

    def _decide(self,i,j,phase):
        if phase=="qualify" and j in self.deferred:
            p,r=self.deferred[j]
            if i in p:
                self.stats["known_hits"]+=1
                return True
            if r is not None and i not in r:
                self.stats["list_rejects"]+=1
                return False
        return super()._decide(i,j,phase)

    def _qualify(self):
        super()._qualify()
        for u,(known,uncertain) in self.deferred.items():
            assert self.boundary[u]==-1 and not self.saved[u] and u not in self.core
            self.saved[u]=list(known)
            if uncertain==():
                self.exhausted.add(u)

    def _scan_cores(self,i,phase):
        if phase=="border" and i in self.deferred:
            known,r=self.deferred[i]
            if r is not None:
                for j in r:
                    self.stats["list_visits"]+=1
                    if j in self.core:
                        yield j
                return
            # An over-budget row must still use the full compatible scans.
            for j in super()._scan_cores(i,phase):
                if j not in known:
                    yield j
            return
        yield from super()._scan_cores(i,phase)
