"""A9 prefix tests. A9_PREFIX_CSV enables export of the paired summary."""
from collections import Counter,defaultdict
import csv
from itertools import product
import os
import unittest

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from test_factor_class_model import posting_graph
from v3a9_prefix import PrefixQuery,union_bounds


class Trace(History,PrefixQuery):
    def _decide(self,i,j,phase):
        start=self.stats["prefix_reads"]
        value=super()._decide(i,j,phase)
        if phase=="qualify" and self.assignment[i]!=self.assignment[j]:
            self.stats["cross_reads"]+=self.stats["prefix_reads"]-start
            self.stats["cross_fallback"]+=(i,j) in self.exact_pairs
        return value


FIELDS="""inputs q_reads q_exact cross_reads cross_fallback metadata_reads
record_inits checks folds fold_cells partial_wins early_chain chain_wins terminal_wins""".split()


class Tests(unittest.TestCase):
    def test_strict(self):
        graph=posting_graph(9,[[1,2,3,4,5],[1,2,4,6,7],[0,1,2,3,6],[1,8],[0,8]])
        for mode in ("counts","terminal","block","chain","both"):
            q=Trace(RawBlockIndex(*graph),"A-B-A","0.8",5,policy=mode)
            i,j=q.members.index([0]),q.members.index([1])
            self.assertEqual((q.degree[i],q.degree[j],q._required(i,j)),(6,9,6))
            self.assertTrue(q.scan(i,j,q.evidence(i,j,{2}),6))
            self.assertEqual(q.stats["fallback"],int(mode in ("counts","block")))

    def test_extrema(self):
        # All ordered triples over three unnamed elements. For each tuple of
        # summaries, enumerate every compatible arrangement and hit labeling.
        cases={}
        for rows in product(range(8),repeat=3):
            for active in range(8):
                used=0
                options=[]
                for row in rows:
                    h=(row&active).bit_count()
                    m=row.bit_count()-h
                    b=(row&~used).bit_count()
                    r=row.bit_count()-b
                    used|=row
                    options.append([(b,r,x,y) for x in range(h+1) for y in range(m+1)])
                hit=(used&active).bit_count()
                miss=used.bit_count()-hit
                for key in product(*options):
                    a,b=cases.get(key,(4,4))
                    cases[key]=min(a,hit),min(b,miss)
        for key,want in cases.items():
            self.assertEqual(union_bounds((r,h,m) for _,r,h,m in key),want,key)
        print("summary states",len(cases))

    def test_paired(self):
        totals=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            count+=1
            rows=full_path_rows(*graph,path)
            truth=reference(rows,eps,mu)
            index=RawBlockIndex(*graph)
            hashes=[bucket(i) for i in range(len(rows))]
            runs={}
            for mode in ("counts","terminal","block","chain","both"):
                q=Trace(index,path,eps,mu,policy=mode,hashes=hashes)
                self.assertEqual(q.run(),truth,(count,mode))
                runs[mode]=q
                base=runs["counts"]
                self.assertEqual(q.trace,base.trace)
                self.assertEqual(q.stats["metadata_reads"],base.stats["metadata_reads"])
                self.assertTrue(q.exact_pairs<=base.exact_pairs)
                self.assertLessEqual(q.stats["q_reads"],base.stats["q_reads"])
                s=totals[group,eps,mode]
                s.update(q.stats)
                s["inputs"]+=1
            self.assertEqual(runs["terminal"].stats["q_reads"],base.stats["q_reads"])
            for mode in ("chain","both"):
                self.assertEqual(runs[mode].exact_pairs,runs["terminal"].exact_pairs)
            self.assertEqual(runs["block"].exact_pairs,base.exact_pairs)
        self.assertEqual(count,460)
        if os.getenv("A9_PREFIX_CSV"):
            with open(os.environ["A9_PREFIX_CSV"],"w",newline="",encoding="utf-8") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","mode",*FIELDS])
                for k,s in sorted(totals.items()):
                    w.writerow([*k,*(s[x] for x in FIELDS)])


if __name__=="__main__":
    unittest.main()
