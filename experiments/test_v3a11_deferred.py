"""Tests of bounded vote deferral against explicit full-path clustering."""
from collections import Counter,defaultdict
from itertools import combinations,product
import csv
import os
import random
import unittest

from audit_semantics import full_path_rows,reference,incidence,fixtures
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from test_v3a11_votes import Observed
from v3a11_deferred import Deferred


class Measured(History,Deferred):
    pass


FIELDS="""inputs queued released discard_nn retained transferred late_nn same_label late_check late_yes
qualify_candidates qualify connect border requests predicate_qualify predicate_total
q_reads prefix_reads q_exact fallback active_visits fallback_visits""".split()


class Tests(unittest.TestCase):
    def check(self,graph,eps,mu,path="A-B-A"):
        rows=full_path_rows(*graph,path)
        truth=reference(rows,eps,mu)
        idx=RawBlockIndex(*graph)
        result={}
        for mode in ("fixed","noncore","all","lazy","pending"):
            typ=Observed if mode=="fixed" else Measured
            opts={} if mode=="fixed" else dict(variant=mode)
            q=typ(idx,path,eps,mu,hashes=[bucket(i) for i in range(len(rows))],**opts)
            self.assertEqual(q.run(),truth,(mode,eps,mu))
            if mode!="fixed" and q.n>=mu:
                if not q.core:
                    q.stats["late_nn"]=sum(map(len,q.deferred))
                self.assertEqual(q.stats["retained"],sum(q.stats[k] for k in
                                       ("transferred","late_nn","same_label","late_check")))
                if mode=="noncore":
                    self.assertEqual(q.stats["retained"],0)
                if mu<=5:
                    answers=set()
                    for i,j,phase,value in q.trace:
                        if value is None:
                            continue
                        key=min(i,j),max(i,j)
                        self.assertNotIn(key,answers)
                        answers.add(key)
                    for i,targets in enumerate(q.deferred):
                        self.assertLessEqual(len(targets),mu-2)
                        if targets:
                            self.assertNotIn(i,q.core)
            result[mode]=q
            if mode=="lazy":
                self.assertEqual(q.trace,result["all"].trace)
                self.assertLessEqual(q.stats["active_visits"],result["all"].stats["active_visits"])
        return result

    def test_exhaustive(self):
        cells=list(product(range(4),range(3)))
        for mask in range(4096):
            self.check(([4,3],[(0,1,[p for i,p in enumerate(cells) if mask>>i&1])]),
                       ("0.5","0.8","1")[mask%3],3)
        edges=list(combinations(range(5),2))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask>>i&1]),"0.9",5)

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.check(posting_graph(0,[]),"1",5)
        self.check(posting_graph(8,[]),"1",5)
        rng=random.Random(1102)
        totals=Counter()
        for trial in range(160):
            n=rng.randrange(8,32)
            tables=[rng.sample(range(n),rng.randrange(2,min(n,9))) for _ in range(n)]
            out=self.check(posting_graph(n,tables),("0.6","0.8","0.9","1")[trial%4],5)
            totals.update(out["all"].stats)
        print("special paths",[(k,totals[k]) for k in FIELDS[1:9]])
        for k in ("queued","released","transferred","discard_nn","late_check","late_yes","same_label"):
            self.assertGreater(totals[k],0,k)

    def test_paired(self):
        groups=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            count+=1
            for mode,q in self.check(graph,eps,mu,path).items():
                s=groups[group,eps,mode]
                s.update(q.stats)
                s["inputs"]+=1
        self.assertEqual(count,460)
        if os.getenv("A11_QUEUE_CSV"):
            with open(os.environ["A11_QUEUE_CSV"],"w",encoding="utf8",newline="") as f:
                out=csv.writer(f)
                out.writerow(["group","epsilon","mode",*FIELDS])
                for label,s in sorted(groups.items()):
                    out.writerow([*label,*(s[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
