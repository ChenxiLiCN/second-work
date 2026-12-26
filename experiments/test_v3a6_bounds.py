"""Synthetic correctness tests for A6. Only tests keep decision traces."""
from collections import Counter
from itertools import combinations, product
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a4_bounds import History
from test_v3a5_capacity import D, example
from v3a6_bounds import FilterQuery, capacity, contribution, fold, mismatch, tier


class Trace(History,FilterQuery):
    def __init__(self,*args,**kwargs):
        self.rejected = set()
        super().__init__(*args,**kwargs)

    def _decide(self,i,j,phase):
        old = self.stats["pruned"]
        yes = super()._decide(i,j,phase)
        if self.stats["pruned"]>old:
            self.rejected.add((i,j,phase))
        return yes


def hand_case():
    tables = [[0,1],[0,*range(2,10)],[1,*range(10,18)]]
    n = 18
    for x in range(2,18):
        tables.append([x,*range(n,n+16)])
        n += 16
    hashes = [0,1]+[2*(j//2+1) for j in range(8)]+[2*(j//2+1)+1 for j in range(8)]
    return posting_graph(n,tables), hashes+list(range(n-18))


class BoundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = Counter()

    @classmethod
    def tearDownClass(cls):
        print("bounds audit",dict(cls.counts))

    def test_integer_optimum(self):
        for k,limit in ((2,3),(3,2)):
            entries = [(t,a,b) for t in range(limit+1)
                       for a in range(t+1) for b in range(t+1)]
            for parts in product(entries,repeat=k):
                choices = []
                for z in product(*(range(t+1) for t,_,_ in parts)):
                    u = sum(max(0,n-p[1]) for n,p in zip(z,parts))
                    v = sum(max(0,n-p[2]) for n,p in zip(z,parts))
                    choices.append((sum(z),u,v))
                terms = [contribution(t,a,b) for t,a,b in parts]
                for u,v in product(range(k*limit+1),repeat=2):
                    opt = max(n for n,x,y in choices if x<=u and y<=v)
                    self.assertEqual(capacity(terms,u,v),opt)
                    self.counts["integer_programs"] += 1

    def test_folding(self):
        self.assertEqual(mismatch(sum(1<<x for x in [0,1,2,6,10,14]),16,11,4),(4,1,True))
        self.assertEqual(fold(51,8,4),3)
        self.assertEqual(mismatch(51,8,3,4),(0,0,True))
        self.assertEqual([tier(d,t) for d,t in [(75,38),(100,50),(720,648)]],[256,256,1024])
        self.assertEqual(tier(10000,5000),0)
        for u in range(256):
            for v in range(16):
                a,b,shared = mismatch(u,8,v,4)
                x = {i for i in range(8) if u>>i&1}
                y = {i for i in range(4) if v>>i&1}
                parents = {i%4 for i in x}
                self.assertEqual((a,b,shared),(sum(i%4 not in y for i in x),
                                             len(y-parents),bool(y&parents)))
                self.assertEqual((b,a,shared),mismatch(v,4,u,8))
                self.counts["fold_pairs"] += 1

    def test_hand_case(self):
        graph,hashes = hand_case()
        results = []
        for mode in ("A6-A","A6-B","A6-C","A6-D"):
            q = Trace(RawBlockIndex(*graph),"A-B-A","0.6",5,variant=mode,
                      groups=2,widths=[64]*len(hashes),hashes=hashes)
            self.assertEqual(q.run(),reference(full_path_rows(*graph,"A-B-A"),"0.6",5))
            i,j = q.members.index([0]),q.members.index([1])
            results.append(q.bound(i,j,1))
            self.assertEqual((i,j,"qualify") in q.rejected,mode!="A6-A")
        self.assertEqual(results,[6,2,2,2])

    def audit_pairs(self,q,rows):
        ids = [m[0] for m in q.members]
        for i,u in enumerate(ids):
            sig = q.signatures[i]
            if not sig:
                continue
            counts = Counter(q.hashes[x]%q.groups for x in rows[u])
            for g,mask in enumerate(sig.parts):
                bits = 0
                for x in rows[u]:
                    if q.hashes[x]%q.groups==g:
                        bits |= 1<<((q.hashes[x]%sig.width)//q.groups)
                self.assertEqual(bits,mask)
                self.assertTrue(sig.low[g]<=counts[g]<=sig.raw[g])
                self.counts["group_intervals"] += 1
            for j,v in enumerate(ids):
                if i==j or v not in rows[u] or not q.signatures[j]:
                    continue
                exact = len(rows[u]&rows[v])
                k = len(set(q.witnesses[i]) & set(q.witnesses[j]))
                mixed = q.mixed(i,j)
                folded = q.mixed(i,j,coarse=True)
                for copies in {1,k}:
                    full = q.bound(i,j,copies)
                    simple = q.bound(i,j,copies,simple=True)
                    self.assertTrue(exact<=full<=simple<=mixed<=folded)
                    self.assertEqual(q.bound(j,i,copies),full)
                    if copies>1:
                        self.assertLessEqual(full,q.bound(i,j,1))
                    for t in {full,full+1,q._required(i,j)}:
                        checks = []
                        rejected = q.gated(i,j,copies,t,record=checks)
                        self.assertEqual(rejected,full<t)
                        last = (0,min(q.degree[i],q.degree[j]))
                        for lo,hi in checks:
                            self.assertTrue(last[0]<=lo<=full<=hi<=last[1])
                            self.counts["envelopes"] += 1
                            last = lo,hi
                        if len(checks)==q.groups+1:
                            self.assertEqual(last,(full,full))
                    self.counts["pair_bounds"] += 1

    def check(self,graph,eps,mu,path="A-B-A",special=False):
        rows = full_path_rows(*graph,path)
        index = RawBlockIndex(*graph)
        baseline = D(index,path,eps,mu,mode="D",chunk=32)
        self.assertEqual(baseline.run(),reference(rows,eps,mu))
        self.counts["inputs"] += 1
        n = len(rows)
        settings = [([4 if x%2 else 16 for x in range(n)],
                     [self.rng.randrange(16) for _ in rows],2)]
        if special:
            settings += [([64]*n,[0]*n,4),([64,256,1024,0]*((n+3)//4),
                          [self.rng.randrange(1024) for _ in rows],4),
                         ([64]*n,list(range(n)),1)]
        for widths,hashes,groups in settings:
            q = Trace(index,path,eps,mu,variant="A6-D",groups=groups,widths=widths[:n],hashes=hashes)
            self.assertEqual(q.run(),baseline.result)
            self.assertEqual(q.trace,baseline.trace)
            self.counts["queries"] += 1
            if n>=mu and mu<=5:
                self.audit_pairs(q,rows)
            else:
                self.assertEqual(q.stats["prefix_reads"],baseline.stats["prefix_reads"])

    def setUp(self):
        self.rng = random.Random(73425)

    def test_exhaustive(self):
        cells = list(product(range(4),range(3)))
        for mask in range(4096):
            pairs = [p for i,p in enumerate(cells) if mask >> i & 1]
            self.check(([4,3],[(0,1,pairs)]),"0.8",3)
        edges = list(combinations(range(5),2))
        cells = list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask >> i & 1]),"0.9",5)
            a = [p for i,p in enumerate(cells[:6]) if mask >> i & 1]
            b = [p for i,p in enumerate(cells[6:],6) if mask >> i & 1]
            self.check(([3,2,2],[(0,1,a),(1,2,b)]),"0.7",2,"A-B-C-B-A")

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"),True)
        for n,tables in [(0,[]),(6,[]),(5,[[0,1,2,3,4]]*3)]:
            self.check(posting_graph(n,tables),"1",5,special=True)
        self.check(example(),"0.9",5,special=True)
        self.check(incidence(7,clique(range(7))),"1",7,special=True)
        self.check(incidence(9,clique(range(1,8))+[(0,v) for v in (1,2,3,4,5,8)]),"0.7",7,special=True)
        for _ in range(35):
            graph = posting_graph(23,[[x for x in range(23) if self.rng.random()<0.23]
                                      for _ in range(15)])
            self.check(graph,"0.8",5,special=True)


if __name__=="__main__":
    unittest.main()
