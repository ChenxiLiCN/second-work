"""Small exact audits and deterministic operation counts for the A8 proof model."""
from collections import Counter, defaultdict
import csv
from itertools import combinations, product
import os
from pathlib import Path
import random
import unittest

from audit_semantics import full_path_rows,reference,incidence,clique,fixtures
from block_candidate_model import RawBlockIndex
from factor_class_model import Components
from test_factor_class_model import posting_graph
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a8_groups import GroupQuery


def star_family(n,shared):
    return posting_graph(n+1 if shared else 2*n,
                         [range(n)]+[[i,n if shared else n+i] for i in range(n)])


class Audit(GroupQuery):
    def verify_group(self,vertices,base,loss,exceptions,strong,weak,forest):
        # Independent full projection in the test only.
        ids=[v[0] for v in self.members]
        adjacent={i:set() for i in vertices}
        for i,j in combinations(vertices,2):
            c=len(self.rows[ids[i]] & self.rows[ids[j]])
            value=base-loss[i]-loss[j]+len(exceptions[i] & exceptions[j])
            if value!=c:
                raise AssertionError(("intersection",i,j,value,c))
            if c>=self._required(i,j):
                adjacent[i].add(j)
                adjacent[j].add(i)
            self.stats["identity_checks"]+=1
        if strong!={i for i in vertices if len(adjacent[i])>=self.mu-1}:
            raise AssertionError("internal core set")
        if any(set(weak[i])!=adjacent[i] or len(weak[i])!=len(adjacent[i])
               for i in vertices if i not in strong):
            raise AssertionError("incomplete weak incidence list")
        ds=Components(self.n)
        for i,j in forest:
            if i not in strong or j not in strong or j not in adjacent[i] or not ds.join(i,j):
                raise AssertionError("invalid core forest")
        for i in strong:
            if any(ds.find(i)!=ds.find(j) for j in adjacent[i]&strong):
                raise AssertionError("missing core path")


KEYS="""inputs vertices raw_factors tested_groups built_groups grouped_vertices
internal_strong newly_core newly_noncore later_core forest_edges weak_stubs
pre_reject post_reject common_read external_read input_support small_columns degree_reads degree_saving_bound
dense_columns exception_pairs class_keys prescan_charge qualify_candidates
merge_copies qualify connect border connect_items border_items requests predicate_total predicate_qualify
predicate_connect predicate_border prefix_reads fallback identity_checks floor_hits component_joins""".split()


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.totals=Counter()

    @classmethod
    def tearDownClass(cls):
        print("audit",dict(cls.totals))

    def check(self,graph,eps,mu,path="A-B-A"):
        index=RawBlockIndex(*graph)
        stamp=index.fingerprint()
        rows=full_path_rows(*graph,path)
        truth=reference(rows,eps,mu)
        results={}
        for mode in ("fixed","all","guard","floor","all_floor","component"):
            q=Audit(index,path,eps,mu,policy=mode,hashes=[bucket(i) for i in range(len(rows))])
            q.rows=rows
            self.assertEqual(q.run(),truth,(mode,eps,mu,path,graph[0]))
            self.assertEqual(stamp,index.fingerprint())
            results[mode]=q
            self.totals["runs"]+=1
            if mode=="all":
                for k in ("identity_checks","dense_columns","exception_pairs","later_core","forest_edges"):
                    self.totals[k]+=q.stats[k]
            if q.n>=mu and mu<=5:
                self.assertFalse(q.spilled)
                if mode in ("floor","all_floor","component"):
                    twin=results["all" if mode=="all_floor" else "fixed"]
                    self.assertEqual((q.boundary,q.saved,q.exhausted),
                                     (twin.boundary,twin.saved,twin.exhausted))
                if mode=="guard":
                    self.assertLessEqual(q.stats["prescan_charge"],4*q.stats["raw_factors"])
            if mu>5:
                self.assertEqual(q.stats["built_groups"],0)
                self.assertEqual(q.stats["predicate_total"],results["fixed"].stats["predicate_total"])
        self.totals["inputs"]+=1
        return results

    def test_families(self):
        for n in (12,32,64,128):
            for shared in (False,True):
                result=self.check(star_family(n,shared),"1",5)
                q=result["guard"]
                self.assertEqual(q.stats["built_groups"],1)
                self.assertEqual(q.stats["internal_strong"],n if shared else 0)
                self.assertEqual(q.stats["forest_edges"],n-1 if shared else 0)
                self.assertEqual(q.stats["exception_pairs"],0)
                print("family",n,shared,[(mode,r.stats["qualify"],r.stats["merge_copies"],
                      r.stats["connect_items"],r.stats["prescan_charge"]) for mode,r in result.items()])

    def test_dense_and_sparse(self):
        comps=self.check(incidence(16,clique(range(8))+clique(range(8,16))),"1",5)
        self.assertGreater(comps["floor"].stats["predicate_total"],0)
        self.assertEqual(comps["component"].stats["predicate_total"],0)
        # Two vertices miss the same dense column. Three share a sparse one.
        tables=[range(10)]+[[i,10] for i in range(2,10)]+[[i,11] for i in (2,3,4)]
        tables.extend([[i,12] for i in range(10)])
        tables.extend([[2,11],[2,11],[2,11]])
        q=self.check(posting_graph(13,tables),"1",3)["all"]
        self.assertGreater(q.stats["dense_columns"],0)
        self.assertGreater(q.stats["exception_pairs"],0)
        # Two endpoints need external votes to become core.
        joined=[[0,1,2],[3,4,5],[0,3],[1,4],[0,6],[3,7]]
        q=self.check(posting_graph(8,joined),"0.3",5)["all"]
        self.assertGreater(q.stats["later_core"],0)
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.check(posting_graph(0,[]),"1",5)
        self.check(incidence(7,clique(range(7))),"1",7)

    def test_exhaustive(self):
        cells=list(product(range(4),range(3)))
        for mask in range(4096):
            pairs=[p for i,p in enumerate(cells) if mask>>i&1]
            self.check(([4,3],[(0,1,pairs)]),("0.5","0.8","1")[mask%3],3)
        edges=list(combinations(range(5),2))
        cells=list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask>>i&1]),"0.9",5)
            a=[p for i,p in enumerate(cells[:6]) if mask>>i&1]
            b=[p for i,p in enumerate(cells[6:],6) if mask>>i&1]
            self.check(([3,2,2],[(0,1,a),(1,2,b)]),"0.7",2,"A-B-C-B-A")

    def test_random(self):
        rng=random.Random(20261228)
        for rep in range(100):
            n=rng.randrange(9,35)
            tables=[range(n//2),range(n//2,n)]
            tables.extend([i for i in range(n) if rng.random()<0.24] for _ in range(10))
            self.check(posting_graph(n,tables),("0.4","0.7","0.9","1")[rep%4],2+rep%4)

    def test_paired(self):
        totals=defaultdict(Counter)
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            result=self.check(graph,eps,mu,path)
            for mode,q in result.items():
                s=totals[group,eps,mode]
                s.update(q.stats)
                s["vertices"]+=q.n
                s["inputs"]+=1
        self.assertEqual(sum(s["inputs"] for s in totals.values()),460*6)
        if os.getenv("A8_CSV"):
            with Path(os.environ["A8_CSV"]).open("w",newline="",encoding="utf8") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","mode",*KEYS])
                for key,s in sorted(totals.items()):
                    w.writerow([*key,*(s[k] for k in KEYS)])


if __name__=="__main__":
    unittest.main()
