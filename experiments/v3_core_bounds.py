"""V3 tiny HIN model for docs/V3_CORE_BOUNDS_20261216.md.

All units are original vertices. Only the candidate lists are filtered.
Degrees, exact predicates, star proofs and role summaries use the full FLI.
"""
from bisect import bisect_left, bisect_right
from heapq import merge
from itertools import groupby, islice, repeat

from factor_class_model import Components, FactorQuery


VARIANTS = {
    "v2": frozenset(),
    "posting": {"posting"},
    "merge": {"merge"},
    "omit": {"omit"},
    "merge_omit": {"merge","omit"},
    "core": {"core"},
    "noncore": {"noncore"},
    "merge_noncore": {"merge","noncore"},
    "full": {"merge", "omit", "core", "noncore"},
}


class BoundsQuery(FactorQuery):
    def __init__(self, index, path, epsilon, mu, *, variant="full"):
        if variant not in VARIANTS:
            raise ValueError("unknown V3 variant")
        self.enabled = VARIANTS[variant]
        super().__init__(index, path, epsilon, mu, compress=False)
        self.extra_core = set()
        self.extra_noncore = set()
        if self.n < mu:
            return
        self.omitted = [set() for _ in range(self.n)]
        self.reduced = {}
        self.tail = [0]*self.n
        self.bucket = [0]*len(self.postings)
        if self.enabled & {"merge", "omit"}:
            for row in self.witnesses:
                if row:
                    owner = min(row, key=lambda w: (-self.mass[w], w))
                    self.bucket[owner] += 1
        self.residual = [d-sum(self.bucket[w] for w in row)
                         for d,row in zip(self.degree,self.witnesses)]
        if "omit" in self.enabled:
            self._filter()

    def _filter(self):
        # Each row sees its witnesses in (bucket weight, witness ID) order.
        # Withdraw lone marks immediately, freeing their budget for later tables.
        for w in sorted(range(len(self.postings)), key=lambda w: (self.bucket[w], w)):
            marked = []
            weight = self.bucket[w]
            for i in self.postings[w]:
                cost = 2*self.residual[i] + self.tail[i] + weight
                if cost*(self.p2+self.q2) < 2*self.p2*self.degree[i]:
                    marked.append(i)
            if len(marked) < 2:
                continue
            for i in marked:
                self.omitted[i].add(w)
                self.tail[i] += weight
            self.stats["omitted_incidences"] += len(marked)
            self.reduced[w] = [i for i in self.postings[w] if w not in self.omitted[i]]

    def _list(self, i, w):
        return self.reduced[w] if w in self.omitted[i] else self.postings[w]

    def core_upper(self, i):
        total = 1
        for w in self.witnesses[i]:
            row = self._list(i,w)
            start, stop = self._window(i,row)
            # The full list contains self, the reduced list excludes it.
            total += stop-start-int(w not in self.omitted[i])
        return min(self.degree[i], total)

    def _initial_noncore(self):
        small = super()._initial_noncore()
        if "noncore" in self.enabled:
            self.extra_noncore = {i for i in range(self.n)
                                  if i not in small and i not in self.core
                                  and self.core_upper(i) < self.mu}
            self.stats["extra_noncore"] = len(self.extra_noncore)
        return small | self.extra_noncore

    def _multi_support(self, i):
        confirmed = {i}
        for w in self.witnesses[i]:
            for j in self.postings[w]:
                self.stats["support_reads"] += 1
                if self.mass[w] < self._required(i,j):
                    break
                confirmed.add(j)
                if len(confirmed) >= self.mu:
                    return True
        return False

    def _seed(self):
        core = super()._seed()
        if "core" in self.enabled and self.mu <= 5:
            self.extra_core = {i for i, row in enumerate(self.witnesses)
                               if i not in core and len(row) >= 2 and self.degree[i] >= self.mu
                               and self._multi_support(i)}
            self.stats["extra_core"] = len(self.extra_core)
        return core | self.extra_core

    def merged(self, i):
        """Return the complete rank stream, with bounds from all surviving copies."""
        streams = []
        for w in self.witnesses[i]:
            row = self._list(i,w)
            start, stop = self._window(i,row)
            if start < stop:
                streams.append(zip(map(row.__getitem__,range(start,stop)), repeat(w)))
        for j, copies in groupby(merge(*streams), key=lambda item: item[0]):
            if j == i:
                continue
            mass = largest = 0
            for _,w in copies:
                if "merge" in self.enabled:
                    mass += self.bucket[w]
                if "merge" in self.enabled or "posting" in self.enabled:
                    largest = max(largest,self.mass[w])
            lower = max(2,largest,mass)
            upper = min(self.degree[i], self.degree[j])
            if "merge" in self.enabled:
                upper = min(upper, mass + min(self.tail[i],self.tail[j]) +
                            self.residual[i]+self.residual[j])
            yield j,lower,upper

    def _stream(self, i):
        # The inherited scheduler consumes each pending decision synchronously.
        for j,lower,upper in self.merged(i):
            self.stats["qualify_candidates"] += 1
            self.bounds = lower,upper
            yield j

    def _decide(self, i, j, phase):
        required = self._required(i,j)
        if phase == "qualify" and required > 2:
            lower, upper = self.bounds
            if lower >= required or upper < required:
                self.stats[phase] += 1
                self.stats["direct_yes" if lower >= required else "direct_no"] += 1
                return lower >= required
        if required > 2:
            self.stats["predicate_"+phase] += 1
            self.stats["predicate_total"] += 1
        return super()._decide(i,j,phase)

    def _scan_cores(self, i, phase):
        connecting = phase == "connect"
        cut = i if connecting else -1
        if (connecting and i not in self.spilled) or (not connecting and not self.spilled):
            cut = max(cut,self.boundary[i])
        seen = set()
        for w in self.witnesses[i]:
            row = self.reduced_core[w] if w in self.omitted[i] else self.core_lists[w]
            lo, hi = self.window[i]
            start = bisect_left(row, max(lo,i+1) if connecting else lo)
            stop = bisect_left(row,hi,start)
            if connecting:
                start = bisect_right(row,self.star_last[w],start,stop)
            after = bisect_right(row,cut,start,stop)
            self.stats["cut_skipped"] += after-start
            for pos in range(after,stop):
                j = row[pos]
                if j not in seen:
                    seen.add(j)
                    yield j

    def _connect(self):
        dsu = Components(self.n)
        for i in self.core:
            for j in self.saved[i]:
                if j in self.core:
                    dsu.join(i,j)
        self.core_lists = [[i for i in row if i in self.core] for row in self.postings]
        self.reduced_core = {w:[i for i in row if i in self.core] for w,row in self.reduced.items()}
        self.star_last = [-1]*len(self.postings)
        for w,row in enumerate(self.core_lists):
            if not row:
                continue
            self.star_last[w] = row[0]
            for j in islice(row,1,None):
                if self.mass[w] < self._required(row[0],j):
                    break
                dsu.join(row[0],j)
                # Store a global rank. A reduced list may lack the star center.
                self.star_last[w] = j
        for i in sorted(self.core):
            for j in self._scan_cores(i,"connect"):
                if dsu.find(i) != dsu.find(j) and not self._covered(i,j):
                    if self._decide(i,j,"connect"):
                        dsu.join(i,j)
        labels = {}
        for i in self.core:
            root = dsu.find(i)
            labels[root] = min(labels.get(root,self.n), self.members[i][0])
        return {i:labels[dsu.find(i)] for i in self.core}

    def _memberships(self, labels):
        groups = [set() for _ in range(self.n)]
        for i in self.core:
            groups[i].add(labels[i])
        for i,targets in enumerate(self.saved):
            for j in targets:
                if (i in self.core) != (j in self.core):
                    core,border = (i,j) if i in self.core else (j,i)
                    groups[border].add(labels[core])
        for i in range(self.n):
            if i in self.core or (not self.spilled and i in self.exhausted):
                continue
            for j in self._scan_cores(i,"border"):
                if not self._covered(i,j) and self._decide(i,j,"border"):
                    groups[i].add(labels[j])
        return groups
