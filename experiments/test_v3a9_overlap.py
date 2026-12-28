"""Tests for A9. Independent whole-path oracle, local operations only."""
from collections import Counter,defaultdict
import csv
from itertools import combinations,product
import os
from pathlib import Path
import random
import unittest

from audit_semantics import full_path_rows,reference,incidence,fixtures,clique
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a9_overlap import OverlapQuery, interval, batch


class Trace(History,OverlapQuery):
    def _decide(self,i,j,phase):
        reads=self.stats["prefix_reads"]
        answer=super()._decide(i,j,phase)
        if phase=="qualify" and self.assignment[i]!=self.assignment[j]:
            self.stats["cross_reads"]+=self.stats["prefix_reads"]-reads
            self.stats["cross_fallback"]+=int((i,j) in self.exact_pairs)
        return answer

    def replay(self):
        # Hindsight only: gather requests already known to have needed
        # qualification fallback, grouped by source and kept in trace order.
        by_source=defaultdict(list)
        for i,j,phase,_ in self.trace:
            if phase=="qualify" and (i,j) in self.exact_pairs:
                by_source[i].append(j)
        for i,candidates in by_source.items():
            active=self._neighbors(i)
            for start in range(0,len(candidates),64):
                targets=candidates[start:start+64]
                tables={w for j in targets for w in self.witnesses[j]}
                direct=sum(self.lengths[j] for j in targets)
                combined=sum(self.mass[w] for w in tables)
                reverse=sum(len(self.witnesses[x]) for x in active)
                self.stats["batches"]+=1
                self.stats["single_batches"]+=len(targets)==1
                self.stats["direct"]+=direct
                self.stats["combined"]+=combined
                self.stats["reverse"]+=reverse
                self.stats["best_entries"]+=min(combined,reverse)
                self.stats["mask_entries"]+=sum(len(self.witnesses[j]) for j in targets)
                counts=batch(self,active,targets)
                forward=batch(self,active,targets,reverse=False)
                for bit,j in enumerate(targets):
                    expect=len(active & self._neighbors(j))
                    if counts[bit]!=expect or forward[bit]!=expect:
                        raise AssertionError("batch intersection mismatch")


FIELDS="""inputs qualify predicate_total predicate_qualify requests prefix_reads q_reads
prefix_resumes prefix_stops fallback q_exact active_visits fallback_visits
metadata_reads cells fields ids initial_wins tightened_yes tightened_no
saved_by_ids id_probes reused_table shared_shortcuts visited_private
zero_cells zero_bypassed refinements rows_built fused_entries cell_queries
cross_reads cross_fallback batches single_batches direct combined reverse best_entries mask_entries""".split()


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit=Counter()

    @classmethod
    def tearDownClass(cls):
        print("audit",dict(cls.audit))

    def test_cells(self):
        for n in range(24):
            for b in range(n+1):
                for hits in range(n+1):
                    lo,hi=interval(n,b,hits)
                    feasible=[k for k in range(b+1) if 0<=hits-k<=n-b]
                    self.assertEqual((lo,hi),(min(feasible),max(feasible)))
                    self.assertEqual(hi-lo,min(b,n-b,hits,n-hits))
                    self.audit["cell_cases"]+=1

    def verify_rows(self,q,rows):
        ids=[v[0] for v in q.members]
        rank={u:i for i,u in enumerate(ids)}
        for i,u in enumerate(ids):
            active={rank[x] for x in rows[u]}
            targets=sorted(active-{i})
            want=[len(rows[u]&rows[ids[j]]) for j in targets]
            for width in (1,4,64):
                result=[]
                for start in range(0,len(targets),width):
                    result.extend(batch(q,active,targets[start:start+width]))
                self.assertEqual(result,want)
                for start in range(0,len(targets),width):
                    self.assertEqual(batch(q,active,targets[start:start+width],reverse=False),
                                     want[start:start+width])
            for j,c in zip(targets,want):
                shared=set(q.witnesses[i])&set(q.witnesses[j])
                p=q.evidence(i,j,shared)
                lo=q.guaranteed(j,shared)
                hi=q.degree[j]
                adjusted=p.s+int(q.assignment[i] not in shared)+int(q.assignment[j] not in shared)
                self.assertTrue(adjusted<=lo<=c)
                oldlo=q.degree[j]-p.max_missing
                oldhi=q.degree[j]+p.slack
                self.assertGreaterEqual(lo,oldlo)
                self.assertLessEqual(hi,oldhi)
                exact=lo
                row=q.witnesses[j]
                self.assertEqual(sum(q.cells[j][w].b for w in row),q.degree[j]-1)
                for w in row:
                    if w in shared:
                        continue
                    table=set(q.postings[w])-{j}
                    b=q.cells[j][w].b
                    hits=len(table&active)
                    low,high=interval(len(table),b,hits)
                    mine={x for x in table if min(set(q.witnesses[x])&set(row),
                          key=lambda z:(-q.mass[z],z))==w}
                    self.assertEqual(len(mine),b)
                    value=len(mine&active)
                    self.assertTrue(low<=value<=high)
                    self.assertEqual(q.refine(j,w,hits,active),value)
                    exact+=value
                    lo+=low
                    hi-=b-high
                    oldlo+=hits
                    oldhi-=len(table)-hits
                    self.assertTrue(oldlo<=lo<=c<=hi<=oldhi)
                    self.audit["steps"]+=1
                self.assertEqual(exact,c)
                self.audit["pairs"]+=1

    def check(self,graph,eps,mu,path="A-B-A",audit=True,settings=None):
        index=RawBlockIndex(*graph)
        saved=index.fingerprint()
        rows=full_path_rows(*graph,path)
        expected=reference(rows,eps,mu)
        hashes=[bucket(i) for i in range(len(rows))]
        settings=settings or ("fixed","counts","ids2","exact","skip0","lazy4","right4")
        results={}
        for mode in settings:
            q=Trace(index,path,eps,mu,mode9=mode,hashes=hashes)
            self.assertEqual(q.run(),expected,(eps,mu,mode))
            results[mode]=q
            self.assertEqual(q.trace,results["fixed"].trace)
            if q.method in ("lazy0","lazy4","right4"):
                self.assertEqual(q.stats["metadata_reads"],0)
                self.assertLessEqual(q.stats["fused_entries"],q.stats["active_visits"]+q.stats["fallback_visits"])
                for j,row in enumerate(q.cells):
                    if row:
                        self.assertEqual(sum(c.b for c in row.values()),q.degree[j]-1)
            self.audit["runs"]+=1
            if mu<=q.n and mu<=5:
                base=results["fixed"]
                self.assertEqual((q.boundary,q.saved,q.exhausted),
                                 (base.boundary,base.saved,base.exhausted))
                if mode=="exact":
                    self.assertEqual(q.stats["q_exact"],0)
                    if audit:
                        self.verify_rows(q,rows)
                if mode not in ("fixed","skip0"):
                    self.assertTrue(q.exact_pairs<=base.exact_pairs)
                    self.assertLessEqual(q.stats["q_reads"],base.stats["q_reads"])
        self.assertEqual(index.fingerprint(),saved)
        self.audit["inputs"]+=1
        return results

    def test_hand(self):
        tables=[[1,2,3],[1,2,3],[1,4],[1,5],[0,1],[0,2,3],[0,6,7]]
        graph=posting_graph(8,tables)
        self.check(graph,"0.8",5)
        for mode in ("fixed","counts"):
            q=Trace(RawBlockIndex(*graph),"A-B-A","0.8",5,mode9=mode)
            i,j=q.members.index([0]),q.members.index([1])
            p=q.evidence(i,j,{4})
            self.assertEqual((q.degree[i],q.degree[j],q._required(i,j),p.slack),(6,6,5,2))
            self.assertFalse(q.scan(i,j,p,5))
            self.assertEqual(q.stats["fallback"],int(mode=="fixed"))
        # Prefix continuation across two candidates with different miss limits.
        gr=posting_graph(103,[[0,1,2],[1,2,*range(3,53)],[2,*range(53,76)],[0,*range(76,103)]])
        q=Trace(RawBlockIndex(*gr),"A-B-A","0.5",5,mode9="counts")
        i,j,k=(q.members.index([x]) for x in range(3))
        for v,t in ((j,25),(k,26)):
            self.assertFalse(q.scan(i,v,q.evidence(i,v,{0}),t))
        self.assertEqual(q.stats["prefix_resumes"],1)

    def test_exhaustive(self):
        cells=list(product(range(4),range(3)))
        for mask in range(4096):
            self.check(([4,3],[(0,1,[p for i,p in enumerate(cells) if mask>>i&1])]),
                       ("0.5","0.8","1")[mask%3],3)
        edges=list(combinations(range(5),2))
        cells=list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask>>i&1]),"0.9",5)
            a=[p for i,p in enumerate(cells[:6]) if mask>>i&1]
            b=[p for i,p in enumerate(cells[6:],6) if mask>>i&1]
            self.check(([3,2,2],[(0,1,a),(1,2,b)]),"0.7",2,"A-B-C-B-A")

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.check(posting_graph(0,[]),"1",5)
        self.check(posting_graph(7,[]),"1",5)
        self.check(incidence(7,clique(range(7))),"1",7)
        self.check(posting_graph(70,[range(70),range(70)]),"1",5)
        rng=random.Random(20261229)
        for r in range(64):
            n=rng.randrange(8,26)
            p=[[i for i in range(n) if rng.random()<0.3] for w in range(12)]
            self.check(posting_graph(n,p+p[:2]),("0.4","0.8","1")[r%3],5)

    def test_paired(self):
        totals=defaultdict(Counter)
        modes=("fixed","two","counts","skip0","ids1","ids2","ids4","exact",
               "lazy0","lazy4","right4")
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            results=self.check(graph,eps,mu,path,False,modes)
            for arm in ("fixed","counts"):
                results[arm].replay()
            for name,q in results.items():
                s=totals[group,eps,name]
                s.update(q.stats)
                s["inputs"]+=1
            for left,right in zip(("counts","ids1","ids2","ids4"),("ids1","ids2","ids4","exact")):
                self.assertTrue(results[right].exact_pairs<=results[left].exact_pairs)
        self.assertEqual(sum(s["inputs"] for s in totals.values()),460*len(modes))
        if os.getenv("A9_CSV"):
            with Path(os.environ["A9_CSV"]).open("w",newline="",encoding="utf8") as stream:
                w=csv.writer(stream)
                w.writerow(["group","epsilon","mode",*FIELDS])
                for key,s in sorted(totals.items()):
                    w.writerow([*key,*(s[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
