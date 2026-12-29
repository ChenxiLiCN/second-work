"""A11: explicit projection checks, small combinatorics and paired workload."""
from collections import Counter,defaultdict
from itertools import combinations,product
import csv
import os
import unittest

from audit_semantics import full_path_rows,reference,incidence,fixtures
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a11_votes import RowQuery,sufficient_edges,SEEDS


class Observed(History,RowQuery):
    pass


FIELDS="""inputs opened local_classes cert_core cert_window cert_complete cert_capacity cert_edges cert_open
sample_reads cheap_core packed_rows pack_reads carry_steps
source_reads reverse_reads thresholds class_tests overlap_tests capacity_updates
lookup qualify_candidates qualify connect border predicate_qualify predicate_total
q_reads prefix_reads q_exact fallback active_visits fallback_visits""".split()


class Tests(unittest.TestCase):
    def check(self,graph,eps,mu,path="A-B-A"):
        rows=full_path_rows(*graph,path)
        truth=reference(rows,eps,mu)
        idx=RawBlockIndex(*graph)
        result={}
        for mode in ("fixed","identity","recover","tight",*SEEDS):
            q=Observed(idx,path,eps,mu,method=mode,hashes=[bucket(i) for i in range(len(rows))])
            self.assertEqual(q.run(),truth,(mode,eps,mu))
            # Check each certificate against the full path relation independently.
            ids=[g[0] for g in q.members] if q.n>=mu else []
            rank={v:i for i,v in enumerate(ids)}
            for i,cert in q.certificates.items():
                if cert.kind=="open" and not cert.known:
                    continue
                x=ids[i]
                if cert.kind!="open":
                    self.assertEqual(cert.kind=="core",truth["cores"][x])
                positives={rank[y] for y in rows[x] if x!=y and
                           len(rows[x]&rows[y])>=q._required(i,rank[y])}
                self.assertTrue(set(cert.known)<=positives)
                if cert.complete:
                    self.assertEqual(set(cert.known),positives)
            if mode=="tight":
                for i,c in result["recover"].certificates.items():
                    if c.kind!="open":
                        self.assertNotEqual(q.certificates[i].kind,"open")
                    if c.complete:
                        self.assertTrue(q.certificates[i].complete)
            if mode in ("packed","combined"):
                for i,c in result["short" if mode=="packed" else "floor"].certificates.items():
                    if c.kind=="core":
                        self.assertEqual(q.certificates[i].kind,"core")
            result[mode]=q
        return result

    def test_budget(self):
        # Enumerate choices of k distinct endpoints with repeated class labels.
        trials=0
        for groups in product(range(2),repeat=5):
            for gap in product((1,2,4),repeat=5):
                costs=[sorted(gap[i] for i in range(5) if groups[i]==j) for j in range(2)]
                for k in (1,2,3,4):
                    low=sufficient_edges(costs,k)
                    for sub in combinations(range(5),k):
                        demand=sum(gap[i] for i in sub)
                        cross=sum(groups[i]!=groups[j] for i,j in combinations(sub,2))
                        self.assertLessEqual(low,max(max(gap[i] for i in sub),(demand+1)//2,demand-cross))
                        trials+=1
        print("budget checks",trials)

    def test_special(self):
        sample=posting_graph(7,[[0,1,2],[0,3,4],[1,3],[2,5],[4,6]])
        q=self.check(sample,"0.85",5)["recover"]
        c=q.certificates[q.members.index([0])]
        self.assertEqual(c.kind,"capacity")
        self.assertFalse(c.complete)
        # The repeated private witness must not be counted as another real edge.
        self.check(posting_graph(7,[[0,1,2],[0,3,4],[1,3],[1,3],[2,5],[4,6]]),"0.85",5)
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.check(posting_graph(0,[]),"1",5)
        self.check(posting_graph(8,[]),"1",5)

    def test_exhaustive(self):
        cells=list(product(range(4),range(3)))
        for mask in range(4096):
            self.check(([4,3],[(0,1,[p for i,p in enumerate(cells) if mask>>i&1])]),
                       ("0.5","0.8","1")[mask%3],3)
        edges=list(combinations(range(5),2))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask>>i&1]),"0.9",5)

    def test_paired(self):
        totals=defaultdict(Counter)
        n=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            n+=1
            for mode,q in self.check(graph,eps,mu,path).items():
                c=totals[group,eps,mode]
                c.update(q.stats)
                c["inputs"]+=1
        self.assertEqual(n,460)
        if os.getenv("A11_CSV"):
            with open(os.environ["A11_CSV"],"w",encoding="utf8",newline="") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","mode",*FIELDS])
                for label,c in sorted(totals.items()):
                    w.writerow([*label,*(c[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
