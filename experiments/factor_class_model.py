"""Exact factor-class clustering model for tiny HINs.

Input is a RawBlockIndex with true inverse relations. Class IDs follow
(degree, minimum member). The query stores no all-pair decision trace.
See docs/EXACT_FACTOR_CLASS_CLUSTERING_20261215.md.
"""
from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
from heapq import merge
from itertools import accumulate, groupby, islice
from math import isqrt


class Components:
    """Union by size. For local runs, stop is the exclusive right endpoint."""

    def __init__(self, n):
        self.parent = list(range(n))
        self.size = [1]*n
        self.stop = list(range(1, n+1))

    def find(self, i):
        while i != self.parent[i]:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i, j):
        a, b = self.find(i), self.find(j)
        if a == b:
            return False
        if self.size[a] < self.size[b]:
            a, b = b, a
        self.parent[b] = a
        self.size[a] += self.size[b]
        self.stop[a] = max(self.stop[a], self.stop[b])
        return True


class FactorQuery:
    """One query. capacity and compress are model controls for validation."""

    def __init__(self, index, path, epsilon, mu, *, compress=True, capacity=4):
        e = Fraction(epsilon)
        if not 0 < e <= 1 or type(mu) is not int or mu < 2:
            raise ValueError("require 0 < epsilon <= 1 and integer mu >= 2")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("positive record capacity required")
        parts = path.split("-")
        if any(len(t) != 1 or not "A" <= t <= "Z" for t in parts):
            raise ValueError("tiny verifier expects single-letter types")
        types = [ord(t)-ord("A") for t in parts]
        if len(types) < 3 or len(types)%2 == 0 or types != types[::-1]:
            raise ValueError("symmetric path with a center required")
        hops = list(zip(types, types[1:]))
        if any(a == b or (a,b) not in index.rows for a,b in hops):
            raise ValueError("missing or unsupported relation")
        self.n = index.counts[types[0]]
        self.mu = mu
        self.capacity = min(mu-1, capacity)
        self.p2, self.q2 = e.numerator**2, e.denominator**2
        self.stats = Counter()
        self.active = None
        self.result = None
        if self.n >= mu:
            self._build_classes(index, hops[:len(hops)//2], compress)

    def _build_classes(self, index, half, compress):
        classes = {}
        members, witnesses = [], []
        for vertex in range(self.n):
            frontier = {vertex}
            for hop in half:
                rows = index.rows[hop]
                frontier = {v for u in frontier for v in rows[u]}
            row = tuple(sorted(frontier))
            self.stats["raw_factors"] += len(row)
            # Distinct isolated vertices have different singleton neighborhoods.
            if compress and row and row in classes:
                members[classes[row]].append(vertex)
            else:
                if compress and row:
                    classes[row] = len(members)
                members.append([vertex])
                witnesses.append(row)

        self.k = len(members)
        self.stats["classes"] = self.k
        self.stats["class_factors"] = sum(map(len, witnesses))
        lists = [[] for _ in range(index.counts[half[-1][1]])]
        for i, row in enumerate(witnesses):
            for w in row:
                lists[w].append(i)
        degree = []
        for i, row in enumerate(witnesses):
            neighbors = {i}
            for w in row:
                neighbors.update(lists[w])
                self.stats["degree_reads"] += len(lists[w])
            degree.append(sum(len(members[j]) for j in neighbors))

        # After renumbering, comparing IDs also breaks all degree ties.
        order = sorted(range(self.k), key=lambda i: (degree[i], members[i][0]))
        self.members = [members[i] for i in order]
        self.weight = list(map(len, self.members))
        self.degree = [degree[i] for i in order]
        self.witnesses = [witnesses[i] for i in order]
        self.postings = [[] for _ in lists]
        for i, row in enumerate(self.witnesses):
            for w in row:
                self.postings[w].append(i)
        self.mass = [sum(self.weight[j] for j in row) for row in self.postings]
        self.window = []
        for d in self.degree:
            minimum = (d*self.p2+self.q2-1)//self.q2
            maximum = d*self.q2//self.p2
            self.window.append((bisect_left(self.degree, minimum),
                                bisect_right(self.degree, maximum)))

    def _required(self, i, j):
        return isqrt((self.p2*self.degree[i]*self.degree[j]-1)//self.q2)+1

    def _neighbors(self, i):
        row = {i}
        for w in self.witnesses[i]:
            row.update(self.postings[w])
        return row

    def _decide(self, i, j, phase):
        """Check an adjacent pair using weighted prefix bounds and exact fallback."""
        self.stats[phase] += 1
        required = self._required(i, j)
        if self.weight[i] + self.weight[j] >= required:
            return True
        if i != self.active:
            self.active = i
            self.active_row = self._neighbors(i)
            self.progress = {}
        upper = 0
        allowed_missing = self.degree[j] - required
        for w in self.witnesses[j]:
            row = self.postings[w]
            offset, hits, misses = self.progress.get(w, (0,0,0))
            if misses > allowed_missing:
                return False
            if 0 < offset < len(row):
                self.stats["prefix_resumes"] += 1
            while offset < len(row):
                v = row[offset]
                offset += 1
                self.stats["prefix_reads"] += 1
                if v in self.active_row:
                    hits += self.weight[v]
                else:
                    misses += self.weight[v]
                if misses > allowed_missing:
                    break
            self.progress[w] = offset, hits, misses
            if misses > allowed_missing:
                if offset < len(row):
                    self.stats["prefix_stops"] += 1
                return False
            if hits >= required:
                return True
            # Only completed postings reach the sum. Overlap makes it an upper bound.
            upper += hits
        if upper < required:
            return False
        self.stats["fallback"] += 1
        return sum(self.weight[v] for v in self._neighbors(j) & self.active_row) >= required

    def _seed(self):
        core = {i for i, size in enumerate(self.weight) if size >= self.mu}
        for w, row in enumerate(self.postings):
            mass = self.mass[w]
            if mass < self.mu:
                continue
            prefix = list(accumulate((self.weight[i] for i in row), initial=0))
            for pos, i in enumerate(row):
                largest = mass**2*self.q2//(self.degree[i]*self.p2)
                end = bisect_right(row, largest, key=self.degree.__getitem__)
                support = prefix[end] + (self.weight[i] if pos >= end else 0)
                if support >= self.mu:
                    core.add(i)
        self.stats["seed_classes"] = len(core)
        return core

    def _window(self, i, row, cut=-1):
        lo, hi = self.window[i]
        start = bisect_left(row, lo)
        stop = bisect_left(row, hi, start)
        if cut >= lo:
            after = bisect_right(row, cut, start, stop)
            self.stats["cut_skipped"] += after-start
            start = after
        return start, stop

    def _stream(self, i):
        streams = []
        for w in self.witnesses[i]:
            row = self.postings[w]
            start, stop = self._window(i, row)
            if start < stop:
                streams.append(map(row.__getitem__, range(start,stop)))
        for j, copies in groupby(merge(*streams)):
            self.stats["popped"] += sum(1 for _ in copies)
            if j != i:
                yield j

    def owner(self, i, j):
        """Earliest scanned endpoint of an adjacent, compatible pair."""
        a, b = sorted((i,j))
        if self.boundary[a] >= b:
            return a
        if self.boundary[b] >= a:
            return b
        return None

    def _covered(self, i, j):
        owner = self.owner(i,j)
        if owner is None:
            return False
        if owner in self.spilled:
            self.stats["rechecks"] += 1
            return False
        self.stats["covered"] += 1
        return True

    def _initial_noncore(self):
        return {i for i, d in enumerate(self.degree) if d < self.mu}

    def _qualify(self):
        self.core = self._seed()
        self.saved = [[] for _ in range(self.k)]
        self.spilled, self.exhausted = set(), set()
        self.boundary = [-1]*self.k
        lower, upper = self.weight.copy(), self.degree.copy()
        decided = self.core | self._initial_noncore()
        stored = 0
        for i in range(self.k):
            if i in decided:
                continue
            for j in self._stream(i):
                self.boundary[i] = j
                if j < i and self.boundary[j] >= i:
                    self.stats["incoming"] += 1
                    continue
                similar = self._decide(i, j, "qualify")
                if similar and i not in self.spilled:
                    if len(self.saved[i]) == self.capacity:
                        self.spilled.add(i)
                        stored -= len(self.saved[i])
                        self.saved[i].clear()
                    else:
                        self.saved[i].append(j)
                        stored += 1
                        self.stats["peak_saved"] = max(stored, self.stats["peak_saved"])
                for v, other in ((i,j),(j,i)):
                    if v in decided:
                        continue
                    if similar:
                        lower[v] += self.weight[other]
                    else:
                        upper[v] -= self.weight[other]
                    if lower[v] >= self.mu:
                        self.core.add(v)
                        decided.add(v)
                    elif upper[v] < self.mu:
                        decided.add(v)
                if i in decided:
                    break
            else:
                self.exhausted.add(i)
                decided.add(i)
        self.stats["overflow_rows"] = len(self.spilled)

    def _connect(self):
        dsu = Components(self.k)
        for i in self.core:
            for j in self.saved[i]:
                if j in self.core:
                    dsu.join(i,j)
        self.core_lists = [[i for i in row if i in self.core] for row in self.postings]
        for w, row in enumerate(self.core_lists):
            for j in islice(row, 1, None):
                if self.mass[w] < self._required(row[0],j):
                    break
                dsu.join(row[0],j)

        runs = [Components(len(row)) for row in self.core_lists]
        for i in sorted(self.core):
            seen = set()
            cut = i if i in self.spilled else max(i, self.boundary[i])
            for w in self.witnesses[i]:
                row = self.core_lists[w]
                local = runs[w]
                pos, stop = self._window(i, row, cut)
                while pos < stop:
                    j = row[pos]
                    if dsu.find(i) == dsu.find(j):
                        end = local.stop[local.find(pos)]
                        while end < stop and dsu.find(i) == dsu.find(row[end]):
                            local.join(pos,end)
                            self.stats["run_merges"] += 1
                            end = local.stop[local.find(pos)]
                        self.stats["core_jumps"] += 1
                        self.stats["core_skipped"] += min(end,stop)-pos
                        pos = end
                        continue
                    if j not in seen:
                        seen.add(j)
                        if not self._covered(i,j) and self._decide(i,j,"connect"):
                            dsu.join(i,j)
                    pos += 1

        minimum = {}
        for i in self.core:
            root = dsu.find(i)
            minimum[root] = min(minimum.get(root, self.n), self.members[i][0])
        return {i: minimum[dsu.find(i)] for i in self.core}

    def _memberships(self, labels):
        groups = [set() for _ in range(self.k)]
        for i in self.core:
            groups[i].add(labels[i])
        for i, targets in enumerate(self.saved):
            for j in targets:
                if (i in self.core) != (j in self.core):
                    core, border = (i,j) if i in self.core else (j,i)
                    groups[border].add(labels[core])
        ends = []
        for row in self.core_lists:
            stop = list(range(1,len(row)+1))
            for pos in range(len(row)-2, -1, -1):
                if labels[row[pos]] == labels[row[pos+1]]:
                    stop[pos] = stop[pos+1]
            ends.append(stop)
        for i in range(self.k):
            if i in self.core or (not self.spilled and i in self.exhausted):
                continue
            seen = set()
            cut = -1 if self.spilled else self.boundary[i]
            for w in self.witnesses[i]:
                row = self.core_lists[w]
                pos, stop = self._window(i, row, cut)
                while pos < stop:
                    j = row[pos]
                    if labels[j] in groups[i]:
                        end = min(stop,ends[w][pos])
                        self.stats["border_skipped"] += end-pos
                        pos = end
                        continue
                    if j not in seen:
                        seen.add(j)
                        if not self._covered(i,j) and self._decide(i,j,"border"):
                            groups[i].add(labels[j])
                    pos += 1
        return groups

    def _expand(self, groups):
        summaries = []
        for row in self.postings:
            touched = set()
            for i in row:
                touched.update(islice(groups[i],2))
                if len(touched) >= 2:
                    break
            summaries.append(tuple(islice(touched,2)))
        for i, members in enumerate(self.members):
            if i in self.core:
                role = "core"
            elif groups[i]:
                role = "border"
            else:
                touched = set()
                for w in self.witnesses[i]:
                    touched.update(summaries[w])
                    if len(touched) >= 2:
                        break
                role = "hub" if len(touched) >= 2 else "outlier"
            for u in members:
                self.result["cores"][u] = i in self.core
                self.result["roles"][u] = role
                self.result["memberships"][u] = sorted(groups[i])

    def run(self):
        if self.result is not None:
            return self.result
        self.result = dict(cores=[False]*self.n, roles=["outlier"]*self.n,
                           memberships=[[] for _ in range(self.n)])
        if self.n >= self.mu:
            self._qualify()
            if self.core:
                labels = self._connect()
                self._expand(self._memberships(labels))
        return self.result
