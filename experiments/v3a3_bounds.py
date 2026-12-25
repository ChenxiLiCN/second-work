"""Query-local cross-witness bounds for the unit-weight A2 scheduler.

Only qualification sees every common witness. Connection, membership and
role recovery use the original scheduler and complete FLI. See
docs/V3_A3_CROSS_WITNESS_BOUND.md and docs/V3_A3_OVERLAP_REFINEMENT.md.
"""
from collections import Counter
from heapq import merge
from itertools import groupby, repeat
from typing import NamedTuple

from v3_core_bounds import BoundsQuery


MODES = ("base", "lite", "common", "heavy", "full")


class Bounds(NamedTuple):
    lower: int
    a2: int
    raw_common: int
    common: int
    light: int
    raw_heavy: int
    lite_heavy: int
    heavy: int

    @property
    def base(self):
        return min(self.a2, self.raw_common + self.light + self.raw_heavy)

    @property
    def lite(self):
        return min(self.a2, self.raw_common + self.light + self.lite_heavy)

    @property
    def full(self):
        return min(self.a2, self.common + self.light + self.heavy)


class CrossQuery(BoundsQuery):
    def __init__(self, index, path, epsilon, mu, *, mode="full", partition="budget"):
        if mode not in MODES:
            raise ValueError("unknown cross-witness variant")
        self.mode = mode
        super().__init__(index, path, epsilon, mu, variant="merge")
        if mu > self.n:
            return
        self.heavy = self._partition(partition)
        self.is_heavy = [int(row[0] in self.heavy) for row in self.members]
        self._summarize()

    def _partition(self, policy):
        """Return original IDs in H. Never partially expand a vertex."""
        if policy == "all_light":
            return set()
        if policy == "all_heavy":
            return set(range(self.n))
        if isinstance(policy, frozenset):
            if any(x < 0 or x >= self.n for x in policy):
                raise ValueError("invalid heavy vertex")
            return set(policy)
        if policy != "budget":
            raise ValueError("unknown expansion policy")
        # Bucket by fanout and break ties by original ID, not by degree rank.
        fanout = [0]*self.n
        for i, row in enumerate(self.witnesses):
            fanout[self.members[i][0]] = len(row)
        buckets = [[] for _ in range(len(self.postings)+1)]
        for x,k in enumerate(fanout):
            buckets[k].append(x)
        budget = self.stats["raw_factors"]
        heavy = set()
        for k, vertices in enumerate(buckets):
            cost = k*(k-1)
            for x in vertices:
                if cost <= budget:
                    budget -= cost
                else:
                    heavy.add(x)
        return heavy

    def _summarize(self):
        size = len(self.postings)
        self.maximum = [0]*size
        self.excess = [0]*size
        self.h = [0]*size
        correct = self.mode != "base"
        if correct:
            self.assigned = [min(row,key=lambda w: (-self.mass[w],w),default=None)
                             for row in self.witnesses]
            self.parent = [None]*size
            self.duplicates = [0]*size
            self.heavy_duplicates = [0]*size
        for w, posting in enumerate(self.postings):
            # Only one sparse co-occurrence row is live at a time.
            co, owners, heavy_owners = Counter(), Counter(), Counter()
            for x in posting:
                self.stats["posting_reads"] += 1
                if self.is_heavy[x]:
                    self.h[w] += 1
                else:
                    for b in self.witnesses[x]:
                        if b != w:
                            co[b] += 1
                            self.stats["co_updates"] += 1
                if correct and self.assigned[x] != w:
                    owner = self.assigned[x]
                    owners[owner] += 1
                    heavy_owners[owner] += self.is_heavy[x]
            self.maximum[w] = max(co.values(), default=0)
            self.excess[w] = sum(co.values())-len(co)
            if owners:
                parent = min(owners,key=lambda b: (-owners[b],b))
                self.parent[w] = parent
                self.duplicates[w] = owners[parent]
                self.heavy_duplicates[w] = heavy_owners[parent]
        self.stats["heavy_entries"] = sum(self.h)

        self.row_max, self.row_excess, self.row_heavy = [], [], []
        self.discount = [0]*self.n
        self.flags = []
        for i, row in enumerate(self.witnesses):
            self.row_max.append(sum(self.maximum[w] for w in row))
            self.row_excess.append(sum(self.excess[w] for w in row))
            self.row_heavy.append(sum(self.h[w] for w in row))
            if correct:
                marks = set(row)
                linked = {w for w in row if self.parent[w] in marks}
                self.stats["link_reads"] += len(row)
                if self.mode != "common":
                    self.discount[i] = sum(self._deduction(i,w) for w in linked)
                if self.mode != "lite":
                    self.flags.append(linked)
        if self.mode == "lite":
            del self.assigned, self.parent, self.duplicates

    def _deduction(self, i, w):
        # The endpoint was already excluded from this side's high-fanout mass.
        return self.heavy_duplicates[w] - self.is_heavy[i]*(self.assigned[i] == self.parent[w])

    def bounds_for(self, i, j, shared):
        """Consume the common witnesses once, including all postings for this pair."""
        shared_mass = largest = shared_count = 0
        common = 2
        shared_max = shared_excess = shared_h = 0
        correction = possible_discount = used_i = used_j = 0
        for w in shared:
            shared_count += 1
            shared_mass += self.bucket[w]
            largest = max(largest, self.mass[w])
            common += self.mass[w]-2
            shared_max += self.maximum[w]
            shared_excess += self.excess[w]
            shared_h += self.h[w]
            if self.mode == "base":
                continue
            possible_discount += self.heavy_duplicates[w]
            if self.mode == "lite":
                continue
            left = w in self.flags[i]
            right = w in self.flags[j]
            if self.mode in ("common","full") and left and right:
                parent = self.parent[w]
                correction += self.duplicates[w] - (self.assigned[i]==parent) - (self.assigned[j]==parent)
            if self.mode in ("heavy","full"):
                if left:
                    used_i += self._deduction(i,w)
                if right:
                    used_j += self._deduction(j,w)
        if not shared_count or i == j:
            raise ValueError("bounds require distinct adjacent endpoints")
        p = len(self.witnesses[i])-shared_count
        q = len(self.witnesses[j])-shared_count
        light = min(q*(self.row_max[i]-shared_max), p*(self.row_max[j]-shared_max),
                    p*q+self.row_excess[i]-shared_excess, p*q+self.row_excess[j]-shared_excess,
                    self.n-len(self.heavy))
        x = self.row_heavy[i]-shared_h-p*self.is_heavy[i]
        y = self.row_heavy[j]-shared_h-q*self.is_heavy[j]
        cap = len(self.heavy)-self.is_heavy[i]-self.is_heavy[j]
        raw = min(x,y,cap)
        lite = min(x-max(0,self.discount[i]-possible_discount),
                   y-max(0,self.discount[j]-possible_discount), cap)
        heavy = min(x-self.discount[i]+used_i, y-self.discount[j]+used_j, cap)
        if self.mode == "lite":
            heavy = lite
        lower = max(2, largest, shared_mass)
        upper = min(self.degree[i],self.degree[j],shared_mass+self.residual[i]+self.residual[j])
        return Bounds(lower,upper,common,common-correction,light,raw,lite,heavy)

    def _stream(self, i):
        streams = []
        for w in self.witnesses[i]:
            row = self.postings[w]
            start,stop = self._window(i,row)
            if start < stop:
                streams.append(zip(map(row.__getitem__,range(start,stop)),repeat(w)))
        for j, copies in groupby(merge(*streams),key=lambda item:item[0]):
            if i == j:
                continue
            def shared():
                for _,w in copies:
                    self.stats["merge_entries"] += 1
                    yield w
            b = self.bounds_for(i,j,shared())
            self.stats["qualify_candidates"] += 1
            self.bounds = b.lower,b.a2
            self.current = b
            yield j

    def _decide(self, i, j, phase):
        if phase == "qualify":
            b = self.current
            t = self._required(i,j)
            if b.lower < t <= b.a2:
                self.stats["a2_pending"] += 1
                if b.common < t:
                    self.stats["opportunities"] += 1
                if b.lower + b.light < t:
                    self.stats["gate_pass"] += 1
                if b.full < t:
                    self.stats["cross_rejects"] += 1
                    self.stats[phase] += 1
                    if b.base < t:
                        self.stats["base_rejects"] += 1
                    else:
                        common_only = b.common+b.light+b.raw_heavy < t
                        heavy_only = b.raw_common+b.light+b.heavy < t
                        kind = {(True,True): "either", (True,False): "common_only",
                                (False,True): "heavy_only", (False,False): "joint_only"}
                        self.stats[kind[common_only,heavy_only]] += 1
                    return False
        return super()._decide(i,j,phase)
