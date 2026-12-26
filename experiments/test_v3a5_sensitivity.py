"""Additional A5 checks on A4-D's unchanged request stream (no timing)."""
from collections import Counter, defaultdict
import csv
import os
from pathlib import Path
import unittest

from audit_semantics import full_path_rows
from block_candidate_model import RawBlockIndex
from test_v3a5_capacity import D, paired
from v3a5_capacity import CapacityQuery


class Pending(D):
    def __init__(self,*args,**kwargs):
        self.requests = []
        super().__init__(*args,**kwargs)

    def _decide(self,i,j,phase):
        previous = self.stats["predicate_total"]
        yes = super()._decide(i,j,phase)
        if previous < self.stats["predicate_total"]:
            self.requests.append((i,j,self._required(i,j),yes))
        return yes


class Sensitivity(unittest.TestCase):
    def test_seeds_and_survivors(self):
        totals = defaultdict(Counter)
        for group,graph,eps,mu,path in paired():
            if mu>5:
                continue
            index = RawBlockIndex(*graph)
            if index.counts[ord(path[0])-65] < mu:
                continue
            base = Pending(index,path,eps,mu,mode="D",chunk=32)
            base.run()
            self.assertEqual(len(base.requests),base.stats["predicate_total"])
            rows = full_path_rows(*graph,path)
            ids = [x[0] for x in base.members]
            ranks = {u:i for i,u in enumerate(ids)}
            for width in (64,256,1024):
                for seed in range(20261225,20261230):
                    q = CapacityQuery(index,path,eps,mu,method="layer",width=width,seed=seed)
                    s = totals[group,eps,mu,width,seed]
                    s["inputs"] += 1
                    s["requests"] += len(base.requests)
                    for i,j,t,yes in base.requests:
                        common = (q.masks[i]&q.masks[j]).bit_count()
                        pruned = common+min(q.loss[i],q.loss[j]) < t
                        s["negative"] += not yes
                        s["pruned"] += pruned
                        if pruned:
                            self.assertFalse(yes)
                    # With q possible pair survivors the layer test cannot certify
                    # a noncore. Stop counting as soon as q witnesses survive.
                    if seed != 20261225:
                        continue
                    q.core = q._seed()
                    q._initial_noncore()
                    s["rows"] += len(q.certified)
                    for i in q.certified:
                        left = ids[i]
                        survivors = 0
                        for v in rows[left]-{left}:
                            j = ranks[v]
                            t = q._required(i,j)
                            if min(q.degree[i],q.degree[j])<t:
                                continue
                            if q.upper(i,j)>=t:
                                survivors += 1
                        self.assertLess(survivors,mu-1)
                        s["survivors"] += survivors
        if os.getenv("A5_SEEDS"):
            with Path(os.environ["A5_SEEDS"]).open("w",newline="",encoding="utf-8") as stream:
                out = csv.writer(stream)
                out.writerow(["group","epsilon","mu","width","seed","inputs","requests",
                              "negative","pruned","certified_default","survivors_default"])
                for key,s in sorted(totals.items()):
                    out.writerow([*key,s["inputs"],s["requests"],s["negative"],s["pruned"],
                                  s.get("rows",""),s.get("survivors","")])
        print("sensitivity groups",len(totals))


if __name__=="__main__":
    unittest.main()
