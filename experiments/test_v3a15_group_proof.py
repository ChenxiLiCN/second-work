"""A15 proof checks only. No production code or server data required."""
from collections import Counter
from fractions import Fraction
from itertools import combinations
from random import Random
import unittest

from v3a13_certificate import Stream, Certificate


def pair(i, j):
    return (min(i, j), max(i, j))


def candidates(n, m, correction, weights, degree):
    # The clique occupies IDs 0..n-1. Do not renumber it when ranking.
    order = sorted(range(n), key=lambda x: (degree[x], -x))
    mass = h = 0
    while h < n and mass < m-1:
        mass += weights[order[h]]
        h += 1
    keep = set(correction)
    for i in order[:h]:
        for j in order:
            if i != j:
                keep.add(pair(i, j))
    tail = order[h:]
    while tail:
        pivot = tail[0]
        leaves, blocked = [], []
        for i in tail[1:]:
            edge = pair(i, pivot)
            if edge in correction:
                blocked.append(i)
            else:
                leaves.append(i)
                keep.add(edge)
        for v in blocked:
            for i in leaves:
                edge = pair(v, i)
                if edge not in correction:
                    keep.add(edge)
                    break
        tail = blocked
    return keep


class Proof(unittest.TestCase):
    def verify(self, rng, n, m, correction, weights, degree, extra=(), common=None):
        base = sum(weights[:n])
        keep = candidates(n, m, correction, weights, degree)
        self.assertLessEqual(len(keep), min(n*(n-1)//2, m*n+2*len(correction)))
        original = Stream(weights, m)
        subset = Stream(weights, m)
        edges = list(extra)
        for i, j in combinations(range(n), 2):
            c = base + correction.get((i, j), 0)
            if common is not None:
                self.assertEqual(c, common[i, j])
            edges.append((i, j, Fraction(c*c, degree[i]*degree[j])))
        rng.shuffle(edges)
        for i, j, s in edges:
            original.add(i, j, s)
        # A different arrival order must also give the exact same certificate.
        for i, j, s in reversed(edges):
            if j >= n or (i, j) in keep:
                subset.add(i, j, s)
        self.assertEqual(original.finish()[:2], subset.finish()[:2])
        return n*(n-1)//2 - len(keep)

    def test_patterns(self):
        # Check only the internal edge stream. One extra common unit per
        # exceptional pair. Equal degrees stress both ID tie rules.
        rng = Random(1501)
        count = omitted = 0
        for n in range(2, 7):
            edges = list(combinations(range(n), 2))
            for mask in range(1 << len(edges)):
                correction = {p: 1 for i, p in enumerate(edges) if mask >> i & 1}
                omitted += self.verify(rng, n, 2, correction, [1]*n, [2*n]*n)
                count += 1
        self.assertEqual((count, omitted), (33866, 38360))

    def test_weighted(self):
        rng = Random(1502)
        omitted = 0
        for _ in range(3000):
            n = rng.randint(3, 26)
            g = n + rng.randint(1, 16)
            m = rng.randint(2, 9)
            weights = [rng.choice([1, 1, 1, 2, 3, 6]) for i in range(g)]
            nb = [set(range(n)) if i < n else {i} for i in range(g)]
            for j in range(n, g):
                for i in rng.sample(range(j), rng.choice([0, 1, 2, 3, rng.randint(0, j)])):
                    nb[i].add(j)
                    nb[j].add(i)
            degree = [sum(weights[k] for k in row) for row in nb]
            correction = Counter()
            for k in range(n, g):
                support = sorted(i for i in nb[k] if i < n)
                for edge in combinations(support, 2):
                    correction[edge] += weights[k]
            extra, common = [], {}
            for i, j in combinations(range(g), 2):
                if j not in nb[i]:
                    continue
                c = sum(weights[k] for k in nb[i] & nb[j])
                if j >= n:
                    extra.append((i, j, Fraction(c*c, degree[i]*degree[j])))
                else:
                    common[i, j] = c
            omitted += self.verify(rng, n, m, correction, weights, degree, extra, common)
        self.assertGreater(omitted, 0)

    def test_missing_bridges(self):
        # A fixed star misses (0,1) when its (1,2) spoke is protected.
        rows = [{0,3}, {0,1}, {0,2}, {0}, {1,2}, {3}]
        cert, _ = Certificate.build(rows, 2)
        self.assertIn((Fraction(16,25), 0, 1), cert.forest)
        self.assertIn((0,1), candidates(4, 2, {(1,2):1}, [1]*4, [5,5,5,4]))

        # A per-row prefix of length 2*exception_degree+1 misses (0,2).
        rows = [{0}, {0,1}, {0,2}, {0,1,2}, {0}, {1}, {2}]
        for i in range(5):
            for _ in range(6-len(rows[i])):
                k = len(rows)
                rows[i].add(k)
                rows.append({k})
        cert, _ = Certificate.build(rows, 2)
        self.assertIn((Fraction(1,4), 0, 2), cert.forest)
        keep = candidates(5, 2, {(1,3):1, (2,3):1}, [1]*5, [10]*5)
        self.assertIn((0,2), keep)


if __name__ == "__main__":
    unittest.main()
