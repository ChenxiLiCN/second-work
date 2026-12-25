"""A4 tiny validation model for V3_A4_SOURCE_CONDITIONED_BOUNDS.md.

E: endpoint + containment. S: E and skip shared postings. D: S and
duplicate budget. H: E and owner histogram. Late: H after d_i reads.
DH: D initialization, H, then D scanning. Only qualification changes.
"""
from collections import Counter
from heapq import merge
from itertools import groupby, repeat
from typing import NamedTuple

from v3_core_bounds import BoundsQuery

MODES = ("E","S","D","H","Late","DH")


class Evidence(NamedTuple):
    shared: frozenset
    lower: int
    upper: int
    s: int
    x: int
    y: int
    contained: bool
    slack: int
    max_missing: int


class SourceQuery(BoundsQuery):
    def __init__(self,index,path,epsilon,mu,*,mode="DH",assignment="longest",chunk=1):
        if mode not in (*MODES,"A2") or assignment not in ("first","longest"):
            raise ValueError("unexpected A4 configuration")
        if chunk not in (1,32):
            raise ValueError("unsupported chunk size")
        super().__init__(index,path,epsilon,mu,variant="merge")
        self.chunk = chunk
        self.mode = mode
        self.budget = mode in ("D","DH")
        self.histogram = mode in ("H","Late","DH")
        self.hist = None
        self.credit = 0
        if self.n < mu:
            return
        self.assignment = [
            (row[0] if assignment=="first" else min(row,key=lambda w:(-self.mass[w],w)))
            if row else None for row in self.witnesses]
        if assignment=="first":
            sizes = Counter(self.assignment)
            self.bucket = [sizes[w] for w in range(len(self.mass))]
            self.residual = [d-sum(self.bucket[w] for w in row)
                             for d,row in zip(self.degree,self.witnesses)]
        if self.budget:
            self.lengths = [sum(self.mass[w] for w in row) for row in self.witnesses]
            self.stats["length_reads"] = self.stats["raw_factors"]

    def evidence(self,i,j,shared):
        common = frozenset(shared)
        k = len(common)
        a,b = len(self.witnesses[i]),len(self.witnesses[j])
        s = sum(self.bucket[w] for w in common)
        lower = max(2,s,max(self.mass[w] for w in common))
        upper = min(self.degree[i],self.degree[j],s+self.residual[i]+self.residual[j])
        slack = missing = 0
        if self.budget:
            slack = self.lengths[j]-self.degree[j]-(b-1)-(k-1)
            missing = self.lengths[j]-sum(self.mass[w] for w in common)-(b-k)
        return Evidence(common,lower,upper,s,int(self.assignment[i] not in common),
                        int(self.assignment[j] not in common),k==a or k==b,slack,missing)

    def merged(self,i):
        streams = []
        for w in self.witnesses[i]:
            row = self.postings[w]
            lo,hi = self._window(i,row)
            if lo < hi:
                streams.append(zip(map(row.__getitem__,range(lo,hi)),repeat(w)))
        for j,copies in groupby(merge(*streams),key=lambda pair:pair[0]):
            if i == j:
                continue
            p = self.evidence(i,j,(w for _,w in copies))
            self.stats["merge_copies"] += len(p.shared)
            self.current = p
            yield j,p.lower,p.upper

    def gate(self,i,j,p,t):
        high = min(self.degree[j]-self.residual[j],p.s+self.residual[i],self.degree[i]-p.x)
        return high+p.x >= t or p.s+p.y+self.residual[j] < t

    def activate(self,i):
        if self.active != i:
            self.active = i
            self.active_row = self._neighbors(i)
            self.progress = {}
            self.hist = None
            self.credit = 0

    def finish(self,rule,answer):
        self.rule = rule
        self.stats[rule] += 1
        return answer

    def probe(self,i,j,p,t):
        self.activate(i)
        if self.hist is None:
            self.hist = Counter(self.assignment[x] for x in self.active_row)
            self.stats["visits"] += len(self.active_row)
            self.stats["builds"] += 1
        hits = misses = 0
        for w in self.witnesses[j]:
            self.stats["probes"] += 1
            count = self.hist[w]
            hits += count
            misses += self.bucket[w]-count
            if hits+p.x >= t:
                return self.finish("h_yes",True)
            if self.degree[j]-misses < t:
                return self.finish("h_no",False)
        return None

    def audit_progress(self,w,offset,hits,misses):
        """Test hook, without any retained per-pair state."""

    def scan(self,i,j,p,t):
        self.activate(i)
        allowed = self.degree[j]-t
        seen = upper_hits = 0
        remaining = p.max_missing
        for w in self.witnesses[j]:
            row = self.postings[w]
            length = len(row)
            offset,hits,misses = self.progress.get(w,(0,0,0))
            self.stats["table_checks"] += 1
            if self.mode in ("S","D","DH") and w in p.shared:
                self.stats["shared_saved"] += length-offset
                offset,hits,misses = length,length,0
            else:
                if misses > allowed:
                    return False
                if 0 < offset < length:
                    self.stats["prefix_resumes"] += 1
                while offset < length and misses <= allowed:
                    end = min(length,offset+self.chunk)
                    while offset < end:
                        if row[offset] in self.active_row:
                            hits += 1
                        else:
                            misses += 1
                        offset += 1
                        self.stats["prefix_reads"] += 1
            self.progress[w] = offset,hits,misses
            self.audit_progress(w,offset,hits,misses)
            if misses > allowed:
                if offset < length:
                    self.stats["prefix_stops"] += 1
                return False
            if hits >= t:
                return True
            upper_hits += hits
            # Only complete private postings. Count the cached prefix once.
            if self.budget and w not in p.shared:
                self.stats["d_tables"] += 1
                seen += misses
                remaining -= length-1-misses
                if seen > allowed+p.slack:
                    return self.finish("d_no",False)
                if remaining <= allowed:
                    return self.finish("d_yes",True)
        if upper_hits < t:
            return False
        self.stats["fallback"] += 1
        return len(self.active_row & self._neighbors(j)) >= t

    def _decide(self,i,j,phase):
        if phase != "qualify":
            # All later phases use the original predicate, including its cursors.
            self.hist = None
            self.credit = 0
            return super()._decide(i,j,phase)
        p,t = self.current,self._required(i,j)
        if t <= 2 or p.lower >= t or p.upper < t:
            return super()._decide(i,j,phase)
        self.stats["pending"] += 1
        answer = None
        if self.mode == "A2":
            pass
        elif p.s+p.x+p.y >= t:
            answer = self.finish("endpoint",True)
        elif p.contained:
            answer = self.finish("contain",True)
        elif self.budget and p.max_missing <= self.degree[j]-t:
            answer = self.finish("init_yes",True)
        elif self.histogram and self.gate(i,j,p,t):
            self.stats["gate_pass"] += 1
            if self.mode != "Late" or (self.active==i and self.credit >= self.degree[i]):
                answer = self.probe(i,j,p,t)
        if answer is not None:
            self.stats[phase] += 1
            self.stats["pre"] += 1
            return answer
        self.activate(i)
        before = self.stats["prefix_reads"]
        if self.mode in ("S","D","DH") or self.chunk > 1 or self.mode == "A2":
            self.stats[phase] += 1
            self.stats["predicate_total"] += 1
            self.stats["predicate_qualify"] += 1
            result = self.scan(i,j,p,t)
        else:
            result = super()._decide(i,j,phase)
        self.credit += self.stats["prefix_reads"]-before
        return result
