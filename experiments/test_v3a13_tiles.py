"""A13 exact word packing. Compare canonical edge sets and every output field."""
from collections import Counter,defaultdict
import csv
from itertools import combinations
import os
import random
import unittest

from audit_semantics import full_path_rows,reference,incidence,clique
from test_factor_class_model import posting_graph
from test_v3a5_capacity import paired
from v3a13_certificate import Certificate,half_rows
from v3a13_tiles import tiled

FIELDS="""inputs classes candidates pairs containment raw_items tiles chunks posting_chunks
degree_chunks right_builds chunk_probes stored_edges lookups degree_skip partial_skip
final_skip snapshots snapshot_sort jump_entries sort_inputs packed_postings
raw_postings raw_left payload raw_reads""".split()


class Tests(unittest.TestCase):
    def check(self,graph,path,epsilons,maximum,verify=True):
        rows=half_rows(graph,path)
        truth=full_path_rows(*graph,path)
        baseline,b=Certificate.build(rows,maximum,width=32)
        expected={(e,m):reference(truth,e,m) for e in epsilons for m in range(2,maximum+1)}
        results={}
        for mode in ("id","owner","owner_cut","hybrid"):
            idx,c=tiled(rows,maximum,owner=mode!="id",prune=mode=="owner_cut",
                        hybrid=mode=="hybrid",audit=verify)
            self.assertEqual(c["candidates"],b["pairs"])
            self.assertLessEqual(c["chunks"],c["raw_items"])
            self.assertLessEqual(c["posting_chunks"],b["posting_reads"])
            self.assertLessEqual(c["chunk_probes"],b["membership_probes"])
            self.assertEqual(c["candidates"],c["pairs"]+c["degree_skip"]+c["partial_skip"]+c["final_skip"])
            if mode!="owner_cut":
                self.assertEqual(idx,baseline.pack())
            if mode=="hybrid":
                self.assertLessEqual(c["payload"],4*c["raw_items"])
                self.assertLessEqual(12*c["posting_chunks"]+4*c["raw_reads"],4*b["posting_reads"])
                self.assertEqual(c["chunk_probes"],results["owner"]["chunk_probes"])
            for key,want in expected.items():
                self.assertEqual(idx.query(*key),want,key)
            results[mode]=c
        return results

    def test_boundaries(self):
        self.check(posting_graph(0,[]),"A-B-A",["1"],5)
        self.check(incidence(11,clique(range(5))+clique(range(5,10))+[(0,5),(0,10),(5,10)]),
                   "A-B-A",["0.42","0.43"],5)
        rng=random.Random(190)
        for n in (63,64,65,129):
            self.check(incidence(n,[(i,j) for i,j in combinations(range(n),2) if rng.random()<0.08]),
                       "A-B-A",["0.3","0.8"],5)
        # Several non-unit weights, isolated vertices, repeated postings.
        self.check(posting_graph(155,[range(80),range(30,151),range(30,151),[1,80,151,152]]),
                   "A-B-A",["0.45","1"],8)

    def test_paired(self):
        agg=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            count+=1
            for mode,s in self.check(graph,path,[eps],5,False).items():
                agg[group,eps,mode].update(s)
                agg[group,eps,mode]["inputs"]+=1
        self.assertEqual(count,460)
        if os.getenv("A13_TILES"):
            with open(os.environ["A13_TILES"],"w",encoding="utf8",newline="") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","mode",*FIELDS])
                for k,c in sorted(agg.items()):
                    w.writerow([*k,*(c[v] for v in FIELDS)])


if __name__=="__main__":
    unittest.main()
