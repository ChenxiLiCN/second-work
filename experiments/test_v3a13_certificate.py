"""A13 tests. All materialized projections or full edge lists are confined to tests."""
from collections import Counter,defaultdict
import csv
from fractions import Fraction
from itertools import combinations
import os
import random
import unittest

from audit_semantics import full_path_rows,reference,incidence,clique,fixtures
from test_v3a5_capacity import paired
from test_factor_class_model import posting_graph
from v3a13_certificate import Certificate,Stream,Union,half_rows,reduce_forest


class Tests(unittest.TestCase):
    def compare(self,graph,path,epsilons,mus,maximum=5,block=None,compress=True):
        truth=full_path_rows(*graph,path)
        index,s=Certificate.build(half_rows(graph,path),maximum,block,compress)
        packed=index.pack()
        self.assertEqual(len(packed.edges),s["protected"]+s["forest"])
        self.assertLessEqual(len(packed.edges),s["pairs"])
        self.assertEqual(len({(x,y) for _,x,y in packed.edges}),len(packed.edges))
        s["stored_edges"]=len(packed.edges)
        for eps in epsilons:
            for mu in mus:
                expected=reference(truth,eps,mu)
                self.assertEqual(index.query(eps,mu),expected,(eps,mu,path))
                self.assertEqual(packed.query(eps,mu),expected,(eps,mu,path))
                s["queries"]+=1
        self.assertLessEqual(s["forest"],max(0,s["classes"]-1))
        self.assertLessEqual(s["slots"],s["classes"]*(maximum-1))
        return index,s

    def test_bridge(self):
        # Ordinary full-graph maximum spanning forest follows a noncore detour.
        graph=incidence(11,clique(range(5))+clique(range(5,10))+[(0,5),(0,10),(5,10)])
        idx,_=self.compare(graph,"A-B-A",["0.42","0.43","0.7"],range(2,6),block=1)
        self.assertEqual(idx.query("0.42",5)["memberships"][5],[0])
        self.assertFalse(idx.query("0.42",5)["cores"][10])
        rows=full_path_rows(*graph,"A-B-A")
        edges=[(Fraction(len(row&rows[v])**2,len(row)*len(rows[v])),i,v)
               for i,row in enumerate(rows) for v in row if v>i]
        naive=reduce_forest(11,edges)
        self.assertNotIn((Fraction(9,49),0,5),naive)
        self.assertIn((Fraction(9,49),0,5),idx.forest)
        idx.forest=naive
        with self.assertRaises(AssertionError):
            idx.query("0.42",5)
        idx.forest=[e for e in naive if 10 not in e[1:]]
        self.assertEqual(idx.query("0.42",5)["memberships"][5],[5])

    def test_all_five(self):
        pairs=list(combinations(range(5),2))
        for mask in range(1024):
            graph=incidence(5,[e for i,e in enumerate(pairs) if mask>>i&1])
            self.compare(graph,"A-B-A",["0.4","0.5","0.8","1"],range(2,6),block=2)

    def test_exhaustive_factors(self):
        for mask in range(4096):
            graph=([4,3],[(0,1,[divmod(k,3) for k in range(12) if mask>>k&1])])
            self.compare(graph,"A-B-A",["0.5","0.9","1"],range(2,6),block=1)

    def test_stream(self):
        # Independently verify all edges retained after streaming, under ties
        # and arbitrary edge order, including evicting several weighted slots.
        rng=random.Random(123)
        for trial in range(240):
            n=rng.randrange(4,25)
            weights=[rng.randrange(1,7) for _ in range(n)]
            maximum=rng.randrange(2,11)
            edges=[(Fraction(rng.randrange(1,8),7),i,j)
                   for i,j in combinations(range(n),2) if rng.random()<0.6]
            rng.shuffle(edges)
            stream=Stream(weights,maximum,block=rng.choice([1,2,11,1000]))
            for s,i,j in edges:
                stream.add(i,j,s)
            top,forest,stats=stream.finish()
            for i in range(n):
                ranked=sorted([(s,u+v-i) for s,u,v in edges if i in (u,v)],reverse=True)
                wanted=[]
                votes=weights[i]
                for s,j in ranked:
                    if votes>=maximum:
                        break
                    wanted.append((s,j))
                    votes+=weights[j]
                self.assertEqual(top[i],wanted)
            residual=[(s,i,j) for s,i,j in edges if (s,j) not in top[i] and (s,i) not in top[j]]
            self.assertEqual(stats["residual"],len(residual))
            self.assertEqual(forest,reduce_forest(n,residual))
            for cutoff in range(1,8):
                x,y=Union(n),Union(n)
                for seq,sets in [(residual,x),(forest,y)]:
                    for s,i,j in seq:
                        if s*7>=cutoff:
                            sets.merge(i,j)
                for i,j in combinations(range(n),2):
                    self.assertEqual(x.find(i)==x.find(j),y.find(i)==y.find(j))

    def test_special(self):
        # Four-cycle: all edges are exactly at two thirds, no rounding allowed.
        cycle=incidence(4,[(0,1),(1,2),(2,3),(3,0)])
        idx,_=self.compare(cycle,"A-B-A",["2/3","0.6666666666666667"],[2,3,4])
        self.assertTrue(all(idx.pack().query("2/3",3)["cores"]))
        self.assertFalse(any(idx.pack().query("0.6666666666666667",3)["cores"]))
        for f in fixtures():
            graph=incidence(f["n"],f["edges"],f.get("duplicate",False))
            self.compare(graph,f.get("path","A-B-A"),[f["epsilon"]],[f["mu"]],max(f["mu"],5))
        for n in (0,1,8):
            index,_=self.compare(posting_graph(n,[]),"A-B-A",["1"],[2,5])
            with self.assertRaises(ValueError):
                index.query("0.3",6)
        graph=posting_graph(40,[range(20),range(11,40),range(11,40),[5,25]])
        for compress in (False,True):
            self.compare(graph,"A-B-A",["0.4","0.5","0.9","1"],range(2,10),9,3,compress)

    def test_paired(self):
        totals=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            index,s=self.compare(graph,path,[eps],[2,3,4,5])
            batch,cost=Certificate.build(half_rows(graph,path),5,width=32)
            self.assertEqual(index,batch)
            self.assertLessEqual(cost["posting_reads"],s["posting_reads"])
            for field in ("posting_reads","right_builds","membership_probes","pairs"):
                s["block_"+field]=cost[field]
            s["inputs"]+=1
            totals[group,eps].update(s)
            count+=1
        self.assertEqual(count,460)
        if os.getenv("A13_CSV"):
            fields="inputs queries vertices classes original_incidences incidences original_edges pairs containment slots protected residual forest stored_edges evicted batches sort_inputs degree_reads posting_reads right_builds membership_probes block_posting_reads block_right_builds block_membership_probes block_pairs".split()
            with open(os.environ["A13_CSV"],"w",encoding="utf8",newline="") as f:
                writer=csv.writer(f)
                writer.writerow(["group","epsilon",*fields])
                for key,s in sorted(totals.items()):
                    writer.writerow([*key,*(s[k] for k in fields)])


if __name__=="__main__":
    unittest.main()
