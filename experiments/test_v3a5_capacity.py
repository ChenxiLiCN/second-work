"""Projection audit and operation counts. No projected graph in the query engine."""
from collections import Counter, defaultdict
import csv
from itertools import combinations, product
import os
from pathlib import Path
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a4_bounds import draws, History
from v3a4_bounds import SourceQuery
from v3a5_capacity import CapacityQuery, fails, insert, combine


class D(History,SourceQuery):
    pass


class A5(History,CapacityQuery):
    pass


def example():
    tables = [list(range(9))]
    next_id = 20
    for v in range(1,9):
        xs = list(range(8+v,20,8))
        tables.extend([v,x] for x in xs)
        for _ in range(11-len(xs)):
            tables.append([v,next_id])
            next_id += 1
    tables.extend([0,x] for x in range(9,20))
    assert next_id == 97
    return posting_graph(next_id,tables)


def paired():
    for group,graph,eps,mu,path in draws():
        yield group,graph,eps,mu,path
    # Separate stress sample with more vertices than any of the fixed widths.
    rng = random.Random(20261225)
    for k in (3,6):
        pairs = [(i,w) for i in range(1152) for w in rng.sample(range(384),k)]
        for eps in ("0.5","0.9"):
            yield "large-k"+str(k),([1152,384],[(0,1,pairs)]),eps,5,"A-B-A"


def variants():
    yield "count","count",False,0
    yield "union","union",False,0
    yield "uniform","uniform",False,0
    for width in (0,64,256,1024):
        suffix = str(width or "exact")
        yield "row-"+suffix,"layer",False,width
        yield "pair-"+suffix,"off",True,width
        yield "both-"+suffix,"layer",True,width
        yield "copy-"+suffix,"copies",False,width
        yield "block-"+suffix,"block",False,width


FIELDS = """inputs target_vertices raw_factors candidates qualify connect border predicate_total
predicate_qualify predicate_connect predicate_border prefix_reads q_reads fallback q_exact
activations active_visits fallback_visits merge_copies tested certified
row_count row_union row_uniform row_layer pair_tests pair_no qual_no late_no
build_words mask_bytes freq_words demand_reads group_entries frequency_items
block_build_words block_bytes blocks_used fringe_items pair_words""".split()


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stats = Counter()

    @classmethod
    def tearDownClass(cls):
        print("audit",dict(cls.stats))

    def test_math(self):
        self.assertTrue(fails([1,1,5,5],[5,8,10,12]))
        self.assertFalse(fails([5]*4,[5,10,15,20]))
        # Every split of a short sequence, including repeated votes.
        for data in product(range(4),repeat=6):
            lhs,rhs = [0]*5,[0]*5
            for m in data[:3]:
                insert(lhs,m)
            for m in data[3:]:
                insert(rhs,m)
            expected = [sum(b for b in (1,2) if sum(bool(b & v) for v in data)>=k)
                        for k in range(1,6)]
            self.assertEqual(combine(lhs,rhs),expected)
        # Include self in a five-member block, subtract only after saturation at five.
        q = A5(RawBlockIndex(*posting_graph(5,[range(5)])),"A-B-A","1",5,
               method="block",width=0,block_size=5)
        self.assertEqual(q.group_bounds(0)[1],[5,10,15,20])

    def check(self,graph,eps,mu,path="A-B-A",*,configs=None,audit=False):
        index = RawBlockIndex(*graph)
        saved = index.fingerprint()
        rows = full_path_rows(*graph,path)
        expected = reference(rows,eps,mu)
        base = D(index,path,eps,mu,mode="D",chunk=32)
        self.assertEqual(base.run(),expected)
        self.stats["inputs"] += 1
        result = {"D":base}
        if configs is None:
            configs = [("ideal","layer",False,0),("p","off",True,3),
                       ("full","layer",True,3),("b","block",True,3),("one","copies",True,1)]
        ids = [v[0] for v in base.members] if base.n>=mu else []
        expected_pairs = {}
        if ids:
            for i,u in enumerate(ids):
                for j in base._neighbors(i):
                    if i!=j and base._required(i,j)<=min(base.degree[i],base.degree[j]):
                        expected_pairs[i,j] = len(rows[u] & rows[ids[j]])
        for name,method,pair,width in configs:
            q = A5(index,path,eps,mu,method=method,pair=pair,width=width,
                   block_size=2 if audit else 8)
            self.assertEqual(q.run(),expected,(name,path,eps,mu))
            self.stats["variants"] += 1
            result[name] = q
            if q.n<mu or mu>5:
                self.assertEqual(q.trace,base.trace)
                self.assertEqual(q.stats["prefix_reads"],base.stats["prefix_reads"])
                self.assertFalse(q.certified)
                self.assertEqual(q.stats["build_words"],0)
                continue
            if method=="off":
                self.assertEqual(q.trace,base.trace)
                self.assertEqual(q.stats["predicate_total"]+q.stats["pair_no"],base.stats["predicate_total"])
            for i in q.certified:
                self.assertFalse(expected["cores"][ids[i]])
                self.assertNotIn(i,q.exhausted)
                self.assertEqual(q.boundary[i],-1)
            self.stats["certified"] += len(q.certified)
            self.assertFalse(q.spilled)
            for i,j,phase,answer in q.trace:
                self.assertEqual(answer,expected_pairs[i,j]>=q._required(i,j))
            self.stats["decisions"] += len(q.trace)
            if audit and method!="off":
                self.inspect(q,ids,rows,expected_pairs)
        self.assertEqual(index.fingerprint(),saved)
        if "ideal" in result:
            self.assertTrue(result["b"].certified <= result["full"].certified <= result["ideal"].certified)
        return result

    def inspect(self,q,ids,rows,pairs):
        for i,u in enumerate(ids):
            m = 0
            for x in rows[u]:
                m |= q.tokens[x]
            self.assertEqual(q.masks[i],m)
            neighbors = [j for j in range(q.n) if (i,j) in pairs]
            demands,capacities = q.group_bounds(i)
            freq = Counter()
            for j in neighbors:
                overlap = m & q.masks[j]
                while overlap:
                    bit = overlap & -overlap
                    freq[bit] += 1
                    overlap -= bit
                self.assertLessEqual(pairs[i,j],q.upper(i,j))
                self.stats["pair_bounds"] += 1
            truth = sorted(max(0,q._required(i,j)-q.loss[i]) for j in neighbors)[:q.mu-1]
            self.assertTrue(len(demands)>=len(truth))
            self.assertTrue(all(a<=b for a,b in zip(demands,truth)))
            for k,c in enumerate(capacities,1):
                exact = sum(min(f,k) for f in freq.values())
                self.assertGreaterEqual(c,exact)
                if q.method=="layer":
                    self.assertEqual(c,exact)
                self.stats["layers"] += 1

    def test_example(self):
        results = self.check(example(),"0.9",5,configs=list(variants()))
        q = results["row-exact"]
        self.assertEqual(q.group_bounds(q.members.index([0])),([18]*4,[20,29,38,47]))
        self.assertEqual(len(q.certified),9)
        self.assertEqual(results["D"].stats["qualify"],36)
        self.assertEqual(results["D"].stats["predicate_total"],8)
        self.assertEqual(len(q.trace),0)
        self.assertEqual(results["pair-exact"].stats["predicate_total"],0)

    def test_exhaustive(self):
        cells = list(product(range(4),range(3)))
        for mask in range(4096):
            pairs = [p for i,p in enumerate(cells) if mask >> i & 1]
            self.check(([4,3],[(0,1,pairs)]),"0.8",3,audit=True)
        edges = list(combinations(range(5),2))
        cells = list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask >> i & 1]),"0.9",5,audit=True)
            a = [p for i,p in enumerate(cells[:6]) if mask >> i & 1]
            b = [p for i,p in enumerate(cells[6:],6) if mask >> i & 1]
            self.check(([3,2,2],[(0,1,a),(1,2,b)]),"0.7",2,"A-B-C-B-A",audit=True)

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"),audit=True)
        for n,tables in [(0,[]),(6,[]),(5,[[0,1,2,3,4]]*3)]:
            self.check(posting_graph(n,tables),"1",5,audit=True)
        for n,edges,eps in [(7,clique(range(7)),"1"),
                             (9,clique(range(1,8))+[(0,v) for v in (1,2,3,4,5,8)],"0.7")]:
            q = self.check(incidence(n,edges),eps,7)["full"]
            self.assertTrue(q.spilled)
            self.assertGreater(q.stats["rechecks"],0)

    def test_paired(self):
        totals = defaultdict(Counter)
        for label,graph,eps,mu,path in paired():
            results = self.check(graph,eps,mu,path,configs=list(variants()))
            base = results["D"]
            for name,q in results.items():
                s = totals[label,eps,mu,name]
                s.update(q.stats)
                s["inputs"] += 1
                s["target_vertices"] += q.n
                s["candidates"] += q.stats["qualify_candidates"]
                if name=="D":
                    continue
                s["certified"] += len(q.certified)
                self.assertTrue(q.certified <= results["row-exact"].certified)
                if name.startswith("copy-") or name.startswith("block-"):
                    self.assertTrue(q.certified <= results["row-"+name.split("-")[1]].certified)
                if name.startswith("both-"):
                    self.assertEqual(q.certified,results["row-"+name.split("-")[1]].certified)
                if name=="row-exact" and mu<=5:
                    self.stats["extra_vs_count"] += len(q.certified-results["count"].certified)
                    self.stats["late_shift"] += q.stats["predicate_border"]-base.stats["predicate_border"]
            self.stats["paired_inputs"] += 1
        if os.getenv("A5_CSV"):
            with Path(os.environ["A5_CSV"]).open("w",newline="",encoding="utf-8") as stream:
                out = csv.writer(stream)
                out.writerow(["group","epsilon","mu","mode",*FIELDS])
                for key,s in sorted(totals.items()):
                    out.writerow([*key,*(s[k] for k in FIELDS)])
        self.assertEqual(self.stats["paired_inputs"],820)


if __name__=="__main__":
    unittest.main()
