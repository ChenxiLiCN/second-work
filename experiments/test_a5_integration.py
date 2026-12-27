"""A5-1024 logical ablations. Synthetic data only. No C++ timings."""
from collections import Counter, defaultdict
import csv
from itertools import product
import os
from pathlib import Path
import unittest

from audit_semantics import full_path_rows, reference
from block_candidate_model import RawBlockIndex
from factor_class_model import Components
from test_factor_class_model import posting_graph
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a6_bounds import FilterQuery


class Full(History,FilterQuery):
    pass


class Toggle(Full):
    """Hold the index fixed. Only change logical decisions, not allocation cost."""
    def __init__(self,*args,arm,**kwargs):
        self.arm = arm
        super().__init__(*args,**kwargs)
        if arm in ("no_mask","no_budget_mask","no_owner_mask"):
            self.use_filter = False
        if arm in ("no_budget","no_budget_mask","no_budget_shared"):
            self.budget = False
            self.mode = "E" if arm=="no_budget_shared" else "S"

    def evidence(self,i,j,shared):
        p = super().evidence(i,j,shared)
        if not self.budget:
            # FilterQuery assumes D is enabled. An inactive budget otherwise
            # returns a zero allowance, bypassing the mask for every pair.
            # A vacuous allowance keeps all otherwise eligible tests enabled.
            return p._replace(max_missing=self.degree[j])
        if self.arm=="unified":
            # Initial duplicate lower expressed solely through shared sizes
            # and the remaining duplicate budget. Containment on the right
            # is already included in this lower bound.
            left_subset = len(p.shared)==len(self.witnesses[i])
            init = 2+sum(self.mass[w]-2 for w in p.shared)-p.slack
            if init!=self.degree[j]-p.max_missing:
                raise AssertionError("duplicate lower mismatch")
            lower = max(p.lower,p.s+p.x+p.y,init,self.degree[i] if left_subset else 0)
            return p._replace(lower=lower,contained=False,x=0,y=0)
        if self.arm=="no_endpoint":
            return p._replace(x=0,y=0)
        if self.arm=="no_containment":
            return p._replace(contained=False)
        if self.arm=="no_owner_upper":
            return p._replace(upper=min(self.degree[i],self.degree[j]))
        if self.arm in ("no_owner","no_owner_mask"):
            single = max(self.mass[w] for w in p.shared)
            return p._replace(s=0,x=0,y=0,lower=max(2,single),upper=min(self.degree[i],self.degree[j]))
        if self.arm=="no_largest":
            return p._replace(lower=max(2,p.s))
        return p

    def _seed(self):
        return set() if self.arm=="no_seed" else super()._seed()

    def _qualify(self):
        super()._qualify()
        if self.arm=="no_reuse":
            # Forget only the qualification evidence before the later phases.
            self.saved = [[] for _ in range(self.n)]
            self.boundary = [-1]*self.n
            self.exhausted.clear()
            self.spilled.clear()

    def _connect(self):
        if self.arm!="no_star":
            return super()._connect()
        sets = Components(self.n)
        for i in self.core:
            for j in self.saved[i]:
                if j in self.core:
                    sets.join(i,j)
        self.core_lists = [[i for i in row if i in self.core] for row in self.postings]
        self.reduced_core = {}
        self.star_last = [-1]*len(self.postings)
        for i in sorted(self.core):
            for j in self._scan_cores(i,"connect"):
                if sets.find(i)!=sets.find(j) and not self._covered(i,j) and self._decide(i,j,"connect"):
                    sets.join(i,j)
        labels = {}
        for i in self.core:
            root = sets.find(i)
            labels[root] = min(labels.get(root,self.n),self.members[i][0])
        return {i:labels[sets.find(i)] for i in self.core}


ARMS = ("unified","no_endpoint","no_containment","no_owner_upper","no_owner",
        "no_largest","no_budget","no_budget_shared","no_mask","no_budget_mask",
        "no_owner_mask","no_seed","no_star","no_reuse")
FIELDS = """inputs qualify_candidates qualify connect border predicate_total predicate_qualify
predicate_connect predicate_border prefix_reads q_reads fallback q_exact activations active_visits
fallback_visits merge_copies endpoint contain init_yes d_yes d_no pruned mask_words""".split()


class Integration(unittest.TestCase):
    def test_identities(self):
        # Every binary incidence matrix. Unordered pairs are checked both ways.
        cells = list(product(range(4),range(3)))
        pairs = 0
        for mask in range(1<<12):
            graph = ([4,3],[(0,1,[p for i,p in enumerate(cells) if mask>>i&1])])
            q = Full(RawBlockIndex(*graph),"A-B-A","0.8",3,variant="A5-1024")
            ids = [xs[0] for xs in q.members]
            rows = full_path_rows(*graph,"A-B-A")
            for i,u in enumerate(ids):
                for j,v in enumerate(ids):
                    if i==j or v not in rows[u]:
                        continue
                    common = set(q.witnesses[i]) & set(q.witnesses[j])
                    p = q.evidence(i,j,common)
                    c = len(rows[u] & rows[v])
                    shared = {ids[x] for w in common for x in q.postings[w]}
                    init = 2+sum(q.mass[w]-2 for w in common)-p.slack
                    self.assertEqual(init,len(rows[v])-p.max_missing)
                    self.assertTrue(max(p.lower,p.s+p.x+p.y,init)<=len(shared)<=c<=p.upper)
                    if len(common)==1:
                        self.assertLessEqual(init,p.lower)
                    if len(common)==len(q.witnesses[j]):
                        self.assertEqual(init,len(rows[v]))
                    misses = 0
                    lower = init
                    for w in q.witnesses[j]:
                        if w in common:
                            continue
                        hit = sum(ids[x] in rows[u] for x in q.postings[w])
                        misses += q.mass[w]-hit
                        lower += hit-1
                        self.assertTrue(lower<=c<=len(rows[v])-misses+p.slack)
                    total_hits = sum(ids[x] in rows[u] for w in q.witnesses[j] for x in q.postings[w])
                    k = len(q.witnesses[j])+len(common)-2
                    self.assertEqual(lower,len(rows[v])-misses)
                    self.assertEqual(lower+p.slack,total_hits-k)
                    if p.slack==0:
                        self.assertEqual(lower,c)
                    pairs += 1
        print("ordered pair identities",pairs)

    def test_endpoint_can_matter(self):
        # Two shared postings cover five people including the endpoints.
        # Extra leaf tables prevent the two endpoints from being seeded.
        tables = [[0,1,2,3],[0,1,4],[0,5,6,7,8],[1,9,10,11,12],[1,9]]
        tables += [[x,*range(13,21)] for x in range(5,13)]
        graph = posting_graph(21,tables)
        truth = reference(full_path_rows(*graph,"A-B-A"),"0.5",5)
        for arm in ("full","unified","no_endpoint"):
            q = Toggle(RawBlockIndex(*graph),"A-B-A","0.5",5,variant="A5-1024",
                       arm=arm,hashes=list(map(bucket,range(21))))
            self.assertEqual(q.run(),truth)
            i,j = q.members.index([0]),q.members.index([1])
            self.assertEqual(q._required(i,j),5)
            self.assertEqual(q.stats["predicate_total"],int(arm=="no_endpoint"))
            if arm=="full":
                self.assertEqual(q.events[i,j],"endpoint")
                p = q.evidence(i,j,[0,1])
                self.assertEqual((p.lower,p.s+p.x+p.y,q.degree[j]-p.max_missing),(4,5,4))

    def test_strict_roles(self):
        # Two disjoint core cliques, a multi-membership border and an
        # unassigned point whose only neighbor is that border.
        tables = [range(5),range(5,10),[0,10],[5,10],[10,11]]
        graph = posting_graph(12,tables)
        rows = full_path_rows(*graph,"A-B-A")
        truth = reference(rows,"0.4",5)
        self.assertEqual(truth["memberships"][10],[0,5])
        self.assertEqual(truth["roles"][11],"hub")
        for arm in ARMS:
            q = Toggle(RawBlockIndex(*graph),"A-B-A","0.4",5,variant="A5-1024",arm=arm)
            self.assertEqual(q.run(),truth)

    def test_ablation(self):
        totals = defaultdict(Counter)
        runs = 0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            index = RawBlockIndex(*graph)
            before = index.fingerprint()
            rows = full_path_rows(*graph,path)
            expected = reference(rows,eps,mu)
            args = dict(variant="A5-1024",hashes=[bucket(i) for i in range(len(rows))])
            base = Full(index,path,eps,mu,**args)
            self.assertEqual(base.run(),expected)
            for arm in ("full",*ARMS):
                q = base if arm=="full" else Toggle(index,path,eps,mu,arm=arm,**args)
                self.assertEqual(q.run(),expected,(group,eps,arm))
                if arm not in ("no_seed","no_star","no_reuse"):
                    self.assertEqual(q.trace,base.trace)
                if arm=="unified":
                    for key in ("predicate_total","prefix_reads","fallback","pruned","activations",
                                "mask_words","q_reads","q_exact"):
                        self.assertEqual(q.stats[key],base.stats[key],key)
                if arm=="no_endpoint":
                    self.assertTrue(0<=q.stats["predicate_total"]-base.stats["predicate_total"]
                                    <=base.stats["endpoint"])
                if arm in ("no_budget","no_budget_shared"):
                    # Removing an initial positive cannot remove any mask rejection.
                    self.assertEqual(q.stats["pruned"],base.stats["pruned"])
                    self.assertEqual(q.stats["predicate_total"]-base.stats["predicate_total"],
                                     base.stats["init_yes"])
                if arm=="no_mask":
                    self.assertEqual(q.stats["predicate_total"]-base.stats["predicate_total"],
                                     base.stats["pruned"])
                counts = totals[group,eps,arm]
                counts.update(q.stats)
                counts["inputs"] += 1
            self.assertEqual(index.fingerprint(),before)
            runs += 1
        self.assertEqual(runs,460)
        if os.getenv("A5_INTEGRATION_CSV"):
            with Path(os.environ["A5_INTEGRATION_CSV"]).open("w",newline="",encoding="utf-8") as stream:
                out = csv.writer(stream)
                out.writerow(["group","epsilon","arm",*FIELDS])
                for key,s in sorted(totals.items()):
                    out.writerow([*key,*(s[k] for k in FIELDS)])
        print("paired",runs,"settings",len(ARMS)+1,"runs",runs*(len(ARMS)+1))


if __name__=="__main__":
    unittest.main()
