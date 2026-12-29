"""Explicit projection and end-to-end checks for A11 residual certificates."""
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
from test_v3a11_votes import Observed
from v3a11_residual import METHODS,ResidualQuery,prepass


class Trial(History,ResidualQuery):
    pass


FIELDS="""inputs opened source_reads reverse_reads core_edges partial raw_ids
group_no extra_masks mask_no extra_incidences cell_checks cell_yes cell_no
saturated_ids retained_before_cap new_complete at_most4 at_most8 overflow retained
known_hits list_rejects list_visits lookup qualify connect border predicate_total
q_reads prefix_reads q_exact fallback active_visits fallback_visits""".split()


class Tests(unittest.TestCase):
    def check(self,graph,eps,mu,path="A-B-A"):
        rows=full_path_rows(*graph,path)
        truth=reference(rows,eps,mu)
        index=RawBlockIndex(*graph)
        hashes=[bucket(i) for i in range(len(rows))]
        args=index,path,eps,mu
        q=Observed(*args,hashes=hashes)
        certs,records,work=prepass(q)
        ids=[g[0] for g in q.members] if q.n>=mu else []
        rank={x:i for i,x in enumerate(ids)}
        for i,cert in certs.items():
            if cert.kind=="open":
                continue
            x=ids[i]
            self.assertEqual(cert.kind=="core",truth["cores"][x])
            positive={rank[y] for y in rows[x] if x!=y and
                      len(rows[x]&rows[y])>=q._required(i,rank[y])}
            self.assertTrue(set(cert.known)<=positive)
            if cert.complete:
                self.assertEqual(set(cert.known),positive)
            if i not in records["group"]:
                continue
            for name in METHODS:
                p,r=records[name][i]
                self.assertEqual(len(set(p+r)),len(p)+len(r))
                self.assertTrue(set(p)<=positive<=set(p+r))
                self.assertTrue(set(r)<=set(records["group"][i].uncertain))
            self.assertTrue(set(records["both"][i].uncertain)<=set(records["mask"][i].uncertain))
            self.assertTrue(set(records["both"][i].uncertain)<=set(records["cell"][i].uncertain))
        outputs={}
        for mode in ("fixed","recover","save","group","mask","cell","both","both4"):
            if mode in ("fixed","recover"):
                a=Observed(*args,method=mode,hashes=hashes)
            else:
                name="both" if mode=="both4" else mode
                a=Trial(*args,certs=certs,records=records.get(name,{}),
                        limit=4 if mode=="both4" else None,hashes=hashes)
                a.stats.update({k:q.stats[k] for k in ("opened","source_reads","reverse_reads")})
                a.stats.update(work.get(name,{}))
            self.assertEqual(a.run(),truth,(mode,eps,mu))
            outputs[mode]=a
        return outputs

    def test_hand(self):
        graph=posting_graph(7,[[0,1,2],[0,3,4],[1,3],[2,5],[4,6]])
        out=self.check(graph,"0.85",5)
        a=out["cell"]
        i=a.members.index([0])
        p,r=a.deferred[i]
        self.assertEqual({a.members[j][0] for j in p},{1,3})
        self.assertEqual(r,())
        self.assertEqual(len(out["group"].deferred[i].uncertain),4)
        # No list truncation: force a zero-slot budget on the partial row.
        q=out["group"]
        fallback=Trial(RawBlockIndex(*graph),"A-B-A","0.85",5,hashes=[bucket(x) for x in range(7)],
                       certs=q.precomputed,records=q.records,limit=0)
        self.assertEqual(fallback.run(),q.result)
        self.assertIsNone(fallback.deferred[i].uncertain)
        self.assertGreater(fallback.stats["overflow"],0)

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.check(posting_graph(0,[]),"1",5)
        self.check(posting_graph(8,[]),"1",5)
        self.check(posting_graph(10,[[0,1,2],[0,3,4],[1,3],[1,3],[2,5],[4,6],[6,7,8,9]]),"0.85",5)

    def test_exhaustive(self):
        cells=list(product(range(4),range(3)))
        for mask in range(4096):
            self.check(([4,3],[(0,1,[p for i,p in enumerate(cells) if mask>>i&1])]),
                       ("0.5","0.8","1")[mask%3],3)
        edges=list(combinations(range(5),2))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask>>i&1]),"0.9",5)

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
        if os.getenv("A11_LIST_CSV"):
            with open(os.environ["A11_LIST_CSV"],"w",encoding="utf8",newline="") as f:
                out=csv.writer(f)
                out.writerow(["group","epsilon","mode",*FIELDS])
                for label,s in sorted(groups.items()):
                    out.writerow([*label,*(s[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
