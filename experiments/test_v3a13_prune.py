"""A13 selective build: correctness against explicit projection, costs vs block build."""
import csv
import os
import unittest
from collections import Counter,defaultdict
from itertools import combinations

from audit_semantics import full_path_rows,reference,incidence,clique
from test_factor_class_model import posting_graph
from test_v3a5_capacity import paired
from v3a13_certificate import Certificate,Stream,half_rows
from v3a13_prune import Snapshot,selective


FIELDS="""inputs candidates pairs containment snapshots snapshot_sort jump_entries lookups
connected mask_marks mask_tests degree_skip mask_skip partial_skip final_skip
posting_reads right_builds probes sort_inputs stored_edges""".split()


class Tests(unittest.TestCase):
    def check(self,graph,path,epsilons,mus,*,refresh=None,bits=64,maximum=5,verify=True):
        rows=full_path_rows(*graph,path)
        c,s=selective(half_rows(graph,path),maximum,refresh=refresh,bits=bits,audit=verify)
        self.assertEqual(s["candidates"],s["pairs"]+sum(s[k] for k in
                         ("degree_skip","mask_skip","partial_skip","final_skip")))
        self.assertLessEqual(s["stored_edges"],max(0,len(c.members)*maximum-1))
        for eps in epsilons:
            for mu in mus:
                self.assertEqual(c.query(eps,mu),reference(rows,eps,mu))
        return s

    def test_all_five(self):
        pairs=list(combinations(range(5),2))
        for mask in range(1024):
            graph=incidence(5,[e for i,e in enumerate(pairs) if mask>>i&1])
            self.check(graph,"A-B-A",["0.4","0.5","2/3","1"],range(2,6),refresh=1,maximum=5)
            self.check(graph,"A-B-A",["0.5","1"],[2,3],refresh=1,maximum=3,bits=0)

    def test_weighted(self):
        for m in (2,3,5,8):
            for b in (0,64):
                self.check(posting_graph(32,[range(14),range(7,25),range(16,32),[7,31]]),
                           "A-B-A",["0.1","0.6","1"],range(2,m+1),maximum=m,refresh=1,bits=b)
        all_equal=self.check(incidence(18,clique(range(18))),"A-B-A",["1"],[2,5],refresh=4)
        self.assertGreater(all_equal["degree_skip"],0)
        graph=incidence(11,clique(range(5))+clique(range(5,10))+[(0,5),(0,10),(5,10)])
        self.check(graph,"A-B-A",["0.42","0.43","0.7"],range(2,6),refresh=1)

    def test_bottleneck(self):
        # A path with high scores is unusable before intermediate vertices are core.
        engine=Stream([1,1,1,1],3)
        engine.add(0,1,1)
        engine.add(1,2,1)
        self.assertEqual(Snapshot(engine,Counter()).bound(0,2),0)
        engine.add(0,3,1)
        engine.add(2,3,1)
        self.assertEqual(Snapshot(engine,Counter()).bound(0,2),1)

    def test_paired(self):
        agg=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            count+=1
            _,old=Certificate.build(half_rows(graph,path),5,width=32)
            old["candidates"]=old["pairs"]
            old["probes"]=old["membership_probes"]
            old["stored_edges"]=old["protected"]+old["forest"]
            old["inputs"]=1
            agg[group,eps,"base"].update(old)
            for b in (0,64):
                s=self.check(graph,path,[eps],[2,3,4,5],bits=b,verify=False)
                self.assertEqual(s["candidates"],old["candidates"])
                for k in ("posting_reads","right_builds","probes"):
                    self.assertLessEqual(s[k],old[k])
                s["inputs"]=1
                agg[group,eps,"degree" if not b else "mask64"].update(s)
        self.assertEqual(count,460)
        if os.getenv("A13_PRUNE"):
            with open(os.environ["A13_PRUNE"],"w",encoding="utf8",newline="") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","mode",*FIELDS])
                for key,c in sorted(agg.items()):
                    w.writerow([*key,*(c[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
