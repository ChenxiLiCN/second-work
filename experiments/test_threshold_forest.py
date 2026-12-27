"""Offline-cost experiment for repeated epsilon queries, separate from A5.

The fixed path is supplied as its deduplicated witness postings. This tiny
oracle deliberately recomputes intersections and uses dense Prim selection.
It measures equivalence, NOT throughput or construction feasibility.
"""
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
import random
import unittest

from audit_semantics import full_path_rows, reference


@dataclass
class ThresholdForest:
    core_at: list
    top: list
    forest: list
    postings: list

    @classmethod
    def build(cls,n,postings,mu):
        if mu<2:
            raise ValueError("mu counts self")
        postings = [tuple(sorted(set(p))) for p in postings]
        witnesses = [[] for _ in range(n)]
        for w,p in enumerate(postings):
            for u in p:
                witnesses[u].append(w)

        def row(u):
            a = {u}
            for w in witnesses[u]:
                a.update(postings[w])
            return a

        def edges(u):
            a = row(u)
            for v in a-{u}:
                b = row(v)
                yield Fraction(len(a & b)**2,len(a)*len(b)),v

        # Squared scores preserve order. Only one temporary sorted row.
        core_at,top = [],[]
        for u in range(n):
            ranked = sorted(edges(u),reverse=True)
            core_at.append(ranked[mu-2][0] if len(ranked)>=mu-1 else 0)
            top.append(ranked[:mu-2])

        # Maximum spanning forest of the clipped scores. Zero edges never
        # qualify at a positive threshold, so they need not be stored.
        todo = set(range(n))
        best = [(0,-1)]*n
        forest = []
        while todo:
            u = max(todo,key=lambda x:best[x])
            todo.remove(u)
            weight,parent = best[u]
            if weight:
                forest.append((weight,parent,u))
            if not core_at[u]:
                continue
            for score,v in edges(u):
                if v in todo:
                    best[v] = max(best[v],(min(score,core_at[u],core_at[v]),u))
        return cls(core_at,top,forest,postings)

    def query(self,epsilon):
        q = Fraction(epsilon)**2
        n = len(self.core_at)
        core = [score>=q for score in self.core_at]
        adj = [[] for _ in range(n)]
        for weight,u,v in self.forest:
            if weight>=q:
                adj[u].append(v)
                adj[v].append(u)
        labels = [set() for _ in range(n)]
        for u in range(n):
            if not core[u] or labels[u]:
                continue
            stack = [u]
            labels[u].add(u)
            while stack:
                v = stack.pop()
                for x in adj[v]:
                    if not labels[x]:
                        labels[x].add(u)
                        stack.append(x)
        for u in range(n):
            if not core[u]:
                for score,v in self.top[u]:
                    if score>=q and core[v]:
                        labels[u].update(labels[v])
        # Only two distinct neighboring labels are needed for a hub.
        touched = [set() for _ in range(n)]
        for p in self.postings:
            ids = set()
            for u in p:
                for c in labels[u]:
                    ids.add(c)
                    if len(ids)==2:
                        break
                if len(ids)==2:
                    break
            for u in p:
                if not labels[u] and len(touched[u])<2:
                    touched[u].update(ids)
        roles = ["core" if core[u] else "border" if labels[u] else
                 "hub" if len(touched[u])>=2 else "outlier" for u in range(n)]
        return dict(cores=core,roles=roles,memberships=[sorted(x) for x in labels])


class ForestTests(unittest.TestCase):
    def audit(self,n,tables):
        edges = [(u,w) for w,p in enumerate(tables) for u in p]
        rows = full_path_rows([n,len(tables)],[(0,1,edges)],"A-B-A")
        for mu in (2,3,5,7):
            idx = ThresholdForest.build(n,tables,mu)
            self.assertLessEqual(len(idx.forest),max(0,n-1))
            self.assertTrue(all(len(p)<=mu-2 for p in idx.top))
            for eps in ("0.4","0.5","0.8","1"):
                self.assertEqual(idx.query(eps),reference(rows,eps,mu),(n,mu,eps,tables))

    def test_all_five_point_graphs(self):
        cells = list(combinations(range(5),2))
        for mask in range(1024):
            self.audit(5,[e for i,e in enumerate(cells) if mask>>i&1])

    def test_overlaps_and_roles(self):
        self.audit(0,[])
        self.audit(6,[])
        self.audit(12,[range(5),range(5,10),[0,10],[5,10],[10,11]])
        rng = random.Random(20261227)
        for _ in range(100):
            p = [[i for i in range(16) if rng.random()<0.25] for _ in range(12)]
            self.audit(16,p+p[:2])


if __name__=="__main__":
    unittest.main()
