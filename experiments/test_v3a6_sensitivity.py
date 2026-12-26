"""Mapping robustness on the A4-D request stream, plus a high-degree fixture."""
from collections import Counter,defaultdict
import csv
import os
from pathlib import Path
import unittest

from audit_semantics import full_path_rows, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from test_v3a5_capacity import D,paired
from test_v3a6_bounds import Trace
from v3a6_bounds import FilterQuery


class Requests(D):
    def __init__(self,*args,**kwargs):
        self.calls = []
        super().__init__(*args,**kwargs)

    def _decide(self,i,j,phase):
        before = self.stats["predicate_total"]
        result = super()._decide(i,j,phase)
        if before < self.stats["predicate_total"]:
            copies = len(self.current.shared) if phase=="qualify" else 1
            self.calls.append((i,j,copies,self._required(i,j),result))
        return result


class Sensitivity(unittest.TestCase):
    def test_degrees(self):
        # The first centers cross the 256/1024 boundary, the last ones test
        # the no-signature path. Private leaf groups have their own owners.
        degrees = [360,390,430,460,720,800,1600,1700,2000,2200]
        n = len(degrees)
        tables = [list(range(n))]
        for i,d in enumerate(degrees):
            left = d-len(degrees)
            while left:
                step = min(15,left)
                tables.append([i,*range(n,n+step)])
                tables.append(list(range(n,n+step+2)))
                n += step+2
                left -= step
        graph = posting_graph(n,tables)
        index = RawBlockIndex(*graph)
        truth = reference(full_path_rows(*graph,"A-B-A"),"0.9",5)
        base = Requests(index,"A-B-A","0.9",5,mode="D",chunk=32)
        self.assertEqual(base.run(),truth)
        for variant in ("A6-A","A6-D","cap"):
            q = Trace(index,"A-B-A","0.9",5,variant=variant)
            self.assertEqual(q.run(),truth)
            self.assertEqual(q.trace,base.trace)
            self.assertGreater(q.stats["mixed_pairs"],0)
            if variant!="cap":
                self.assertGreater(q.stats["no_mask"],0)
            else:
                self.assertEqual(q.stats["no_mask"],0)
            print("high degree",variant,*(q.stats[k] for k in
                  ("requests","mixed_pairs","no_mask","pruned","prefix_reads")))

    def test_mappings(self):
        totals = defaultdict(Counter)
        for label,graph,eps,mu,path in paired():
            if mu>5:
                continue
            index = RawBlockIndex(*graph)
            d = Requests(index,path,eps,mu,mode="D",chunk=32)
            d.run()
            self.assertEqual(len(d.calls),d.stats["predicate_total"])
            if not d.calls:
                continue
            sample = "stress" if label.startswith("large-") else "main"
            for seed in range(20261225,20261230):
                q = FilterQuery(index,path,eps,mu,variant="A6-C",seed=seed)
                s = totals[sample,seed]
                s["requests"] += len(d.calls)
                fixed = FilterQuery(index,path,eps,mu,variant="A5-256",seed=seed)
                self.assertEqual(fixed.hashes,q.hashes)
                for i,j,copies,t,truth in d.calls:
                    if fixed.mixed(i,j)<t:
                        self.assertFalse(truth)
                        s["fixed256"] += 1
                    if not q.signatures[i] or not q.signatures[j]:
                        s["no_mask"] += 1
                        continue
                    mixed = q.mixed(i,j)
                    uneven = q.widths[i]!=q.widths[j]
                    coarse = q.mixed(i,j,coarse=True) if uneven else mixed
                    s["mixed"] += uneven
                    if mixed<t:
                        simple = full = mixed
                    else:
                        simple = q.bound(i,j,copies,simple=True)
                        full = simple if simple<t else q.bound(i,j,copies)
                    self.assertTrue(full<=simple<=mixed<=coarse)
                    s["fold"] += coarse<t
                    s["A"] += mixed<t
                    s["B"] += simple<t
                    s["C"] += full<t
                    if full<t:
                        self.assertFalse(truth)
        print("seeds",len(totals))
        self.assertEqual(len(totals),10)
        if os.getenv("A6_SEEDS"):
            with Path(os.environ["A6_SEEDS"]).open("w",newline="",encoding="utf-8") as stream:
                out = csv.writer(stream)
                keys = "requests no_mask mixed fold A B C fixed256".split()
                out.writerow(["sample","seed",*keys])
                for key,s in sorted(totals.items()):
                    out.writerow([*key,*(s[k] for k in keys)])


if __name__=="__main__":
    unittest.main()
