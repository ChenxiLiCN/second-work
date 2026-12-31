"""Admission depends on the schema and rows only. No workload is an input."""
import random
import unittest

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from v3a9_overlap import OverlapQuery
from v3a13_schema import SchemaIndex


class Tests(unittest.TestCase):
    def audit(self,graph,limit=None):
        idx=SchemaIndex.build(graph,5,pair_limit=limit)
        raw=RawBlockIndex(*graph)
        weights=sum(len(set(edges)) for _,_,edges in graph[1])
        self.assertLessEqual(sum(t["incidences"] for t in idx.work.values()),4*weights)
        self.assertLessEqual(len(idx.tables),4*len(graph[1]))
        used=[]
        def fallback(p,e,m):
            used.append(p)
            return OverlapQuery(raw,p,e,m,mode9="fixed").run()
        routes=[p for p in idx.work]
        for p in ("A-B-C-B-A","C-B-A-B-C","A-B-C-D-C-B-A","A-B-A-B-A"):
            if p not in routes:
                routes.append(p)
        for path in routes:
            truth=full_path_rows(*graph,path)
            for mu in (2,5,6):
                for eps in ("0.5","0.9","1"):
                    before=len(used)
                    self.assertEqual(idx.query(path,eps,mu,fallback),reference(truth,eps,mu))
                    self.assertEqual(len(used)-before,int(path not in idx.tables or mu>5))
        return idx,len(routes)*9,len(used)

    def test_admission(self):
        graph=([6,8,3,2],[(0,1,[(i%6,i) for i in range(8)]+[(0,0),(0,1)]),
                            (1,2,[(i,i%3) for i in range(8)]),
                            (2,3,[(0,0),(1,0),(2,1)])])
        idx,_,_=self.audit(graph)
        self.assertIn("A-B-C-B-A",idx.tables)
        self.assertNotIn("A-B-C-D-C-B-A",idx.tables)
        cap,_,_=self.audit(graph,0)
        self.assertTrue(any(not r["admitted"] for r in cap.work.values()))

    def test_random(self):
        rng=random.Random(1304)
        total=miss=0
        for i in range(40):
            sizes=[rng.randrange(6,14) for _ in range(4)]
            rel=[]
            for a,b in [(0,1),(1,2),(2,3),(3,0)]:
                edges=[(x,y) for x in range(sizes[a]) for y in range(sizes[b])
                       if rng.random()<(.08,.25,.6)[(i+a)%3]]
                rel.append((a,b,edges+edges[:2]))
            _,n,k=self.audit((sizes,rel),[0,20,None,None][i%4])
            total+=n
            miss+=k
        print("random queries",total,"index",total-miss,"fallback",miss)


if __name__=="__main__":
    unittest.main()
