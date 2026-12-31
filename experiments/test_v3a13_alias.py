"""A13 terminal reductions. All tests are on synthetic graphs only."""
from collections import Counter,defaultdict
from itertools import product
import random
import unittest

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from v3a9_overlap import OverlapQuery
from v3a13_alias import AliasIndex,dominated,verify_rows


class Tests(unittest.TestCase):
    def test_exhaustive(self):
        # All 3 x 3 and 3 x 2 relations, including unoccupied columns.
        accepted=equal=checked=0
        for r in range(512):
            up={y:{x for x in range(3) if r>>(3*y+x)&1} for y in range(3)}
            old={(x,y) for row in up.values() for x,y in product(row,repeat=2)}
            for s in range(64):
                out={y:{z for z in range(2) if s>>(2*y+z)&1} for y in range(3)}
                merged=[set().union(*(up[y] for y in up if z in out[y])) for z in range(2)]
                new={(x,y) for row in merged for x,y in product(row,repeat=2)}
                equal+=old==new
                if dominated(up,out,Counter()):
                    accepted+=1
                    self.assertEqual(new,old)
                else:
                    forward={x:{y for y in up if x in up[y]} for x in range(3)}
                    back={z:{y for y in out if z in out[y]} for z in range(2)}
                    ok=verify_rows(forward,up,out,back,Counter())
                    self.assertEqual(ok,old==new)
                    checked+=ok
        self.assertEqual(accepted+checked,equal)
        self.assertGreater(accepted,0)
        self.assertLess(accepted,equal)
        print("relation pairs",512*64,"equivalent",equal,"certified",accepted)

    def check(self,graph,paths,budget=None,exact=False):
        idx=AliasIndex.build(graph,5,reduction_limit=budget,exact=exact)
        if budget is not None:
            self.assertLessEqual(idx.stats["work"],budget)
        raw=RawBlockIndex(*graph)
        n=Counter()
        for path in paths:
            truth=full_path_rows(*graph,path)
            for mu in (2,5,6):
                key=idx.route(path,mu)
                if key is not None:
                    self.assertEqual(full_path_rows(*graph,key),truth)
                for eps in ("0.5","0.9","1"):
                    used=[]
                    def fallback(p,e,m):
                        used.append(p)
                        return OverlapQuery(raw,p,e,m,mode9="fixed").run()
                    ans=idx.query(path,eps,mu,fallback)
                    self.assertEqual(ans,reference(truth,eps,mu))
                    self.assertEqual(used,[] if key is not None else [path])
                    n["fallback" if used else "direct" if key==path else "alias"]+=1
        return idx,n

    def test_counterexamples(self):
        # Diagonal loss on B becomes a lost edge after the shared prefix A-B.
        graph=([2,1,1,1],[(0,1,[(0,0),(1,0)]),(1,2,[(0,0)]),(2,3,[])])
        path="A-B-C-D-C-B-A"
        idx,_=self.check(graph,[path])
        self.assertIsNone(idx.route(path,2))
        self.assertNotEqual(full_path_rows(*graph,path),full_path_rows(*graph,"A-B-C-B-A"))
        # Merging disjoint columns adds a new edge.
        graph=([2,2,1],[(0,1,[(0,0),(1,1)]),(1,2,[(0,0),(1,0)])])
        idx,_=self.check(graph,["A-B-C-B-A"])
        self.assertNotIn((0,1,2),idx.good)

    def test_chain(self):
        # B-C has multiple descendants and nested incoming columns.
        graph=([6,3,4,4],[(0,1,[(0,0),(1,0),(1,1),(2,2),(3,2),(4,2)]),
                           (1,2,[(0,0),(1,0),(0,1),(2,2),(2,3)]),
                           (2,3,[(i,i) for i in range(4)])])
        paths=["A-B-A","A-B-C-B-A","A-B-C-D-C-B-A"]
        idx,n=self.check(graph,paths)
        self.assertEqual(idx.route(paths[-1],5),paths[0])
        self.assertEqual(n["alias"],12)
        for budget in (0,1,4,10):
            other,_=self.check(graph,paths,budget)
            self.assertTrue(other.good<=idx.good)
        self.assertIsNone(self.check(graph,paths,0)[0].route(paths[-1],5))

    def test_union_cover(self):
        # Three two-member columns jointly cover a triangle. None dominates.
        graph=([3,3,2],[(0,1,[(i,j) for i in range(3) for j in range(3) if i!=j]),
                        (1,2,[(i,j) for i in range(3) for j in range(2)])])
        paths=["A-B-C-B-A"]
        fast,_=self.check(graph,paths)
        precise,_=self.check(graph,paths,exact=True)
        self.assertIsNone(fast.route(paths[0],5))
        self.assertEqual(precise.route(paths[0],5),"A-B-A")
        for limit in (0,2,12,25,50):
            capped,_=self.check(graph,paths,budget=limit,exact=True)
            self.assertTrue(capped.good<=precise.good)

    def test_random(self):
        rng=random.Random(1305)
        counts=defaultdict(Counter)
        for i in range(50):
            sizes=[10,7,8,9]
            rel=[]
            for a,b in ((0,1),(1,2),(2,3),(3,0)):
                cells=product(range(sizes[a]),range(sizes[b]))
                edges=[p for p in cells if rng.random()<0.23]
                if i%2 and a in (1,2):
                    edges=[(j,j) for j in range(sizes[a])]
                rel.append((a,b,edges+edges[:2]))
            paths=["A-B-A","A-B-C-B-A","C-B-A-B-C","A-B-C-D-C-B-A","A-B-A-B-A"]
            idx,n=self.check((sizes,rel),paths)
            counts[i%2].update(n)
            precise,k=self.check((sizes,rel),paths,exact=True)
            self.assertTrue(idx.good<=precise.good)
            counts[2+i%2].update(k)
        print("ordinary random",dict(counts[0]),"with injective steps",dict(counts[1]))
        print("exact",dict(counts[2]),dict(counts[3]))
        self.assertGreater(counts[1]["alias"],0)


if __name__=="__main__":
    unittest.main()
