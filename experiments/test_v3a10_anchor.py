"""A10 structural bounds. Local proof checks, no change to the C++ scheduler."""
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from itertools import combinations, product
import os
import unittest

from audit_semantics import full_path_rows, reference
from block_candidate_model import RawBlockIndex
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a9_overlap import OverlapQuery


def lift(a, b, start):
    # a,b contain the closed degrees of all posting members, in sorted order.
    while True:
        improved=max(len(a)+bisect_left(b,start),len(b)+bisect_left(a,start))
        if improved<=start:
            return start
        start=improved


class Trace(History,OverlapQuery):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,mode9="fixed",**kwargs)
        self.records=[]

    def _decide(self,i,j,phase):
        s=self.stats
        req,back,reads=s["requests"],s["predicate_qualify"],s["prefix_reads"]
        value=super()._decide(i,j,phase)
        if phase=="qualify":
            self.records.append((i,j,value,s["requests"]-req,s["predicate_qualify"]-back,
                                 s["prefix_reads"]-reads))
        return value


def prepare(postings,docs,degree):
    # The sets below are oracles, never assumed available to the online algorithm.
    members=list(map(set,postings))
    degrees=[sorted(degree[x] for x in p) for p in postings]
    order=[sorted(row,key=lambda w:(-len(postings[w]),w)) for row in docs]
    owner=[row[0] if row else None for row in order]
    sizes=Counter(owner)
    unions={}
    for k in (1,2,3,4):
        for row in order:
            key=tuple(row[:k])
            if key not in unions:
                unions[key]=set().union(*(members[w] for w in key))
    return degrees,order,sizes,unions


def bounds(i,j,prepared):
    degrees,order,sizes,unions=prepared
    a,b=order[i][0],order[j][0]
    start=max(len(degrees[a]),len(degrees[b]),sizes[a]+(sizes[b] if a!=b else 0))
    first=lift(degrees[a],degrees[b],start)
    yield "size",start
    yield "lift",first
    for k in (1,2,3,4):
        x,y=tuple(order[i][:k]),tuple(order[j][:k])
        yield "sum"+str(k),len(unions[x])+len(unions[y])
        yield "top"+str(k),len(unions[x]|unions[y])


FIELDS="""inputs pairs mask backend reads negatives cross backend_cross excluded
excluded_mask excluded_backend excluded_reads excluded_cross backend_cross_cut
keys covered_keys""".split()


def measure(q,totals):
    prepared=prepare(q.postings,q.witnesses,q.degree)
    order=prepared[1]
    keys=defaultdict(set)
    used=defaultdict(set)
    for name in ("size","lift","sum1","top1","sum2","top2","sum3","top3","sum4","top4"):
        totals[name]["inputs"]+=1
    for i,j,yes,mask,back,reads in q.records:
        t=q._required(i,j)
        limit=q.degree[i]+q.degree[j]-t
        cross=order[i][0]!=order[j][0]
        tests=dict(bounds(i,j,prepared))
        assert tests["size"]<=tests["lift"]<=tests["top1"]<=tests["top2"]<=tests["top3"]<=tests["top4"]
        for name,lower in tests.items():
            cut=lower>limit
            # The sum is only a necessary size gate, never a rejection certificate.
            if not name.startswith("sum"):
                assert not (cut and yes)
            k=int(name[-1]) if name[-1].isdigit() else 1
            key=tuple(sorted((tuple(order[i][:k]),tuple(order[j][:k]))))
            keys[name].add(key)
            if cut:
                used[name].add(key)
            c=totals[name]
            c.update(pairs=1,mask=mask,backend=back,reads=reads,negatives=not yes,
                     cross=cross,backend_cross=back*cross,excluded=cut,excluded_mask=cut*mask,
                     excluded_backend=cut*back,excluded_reads=cut*reads,
                     excluded_cross=cut*cross,backend_cross_cut=cut*back*cross)
    for name in keys:
        totals[name].update(keys=len(keys[name]),covered_keys=len(used[name]))


class Tests(unittest.TestCase):
    def test_closure(self):
        # A common member must have closed degree >= the actual union.
        self.assertEqual(lift([4,4,4,6],[3,4,6],4),6)
        self.assertEqual(lift([4,4,4,4],[4,4,4],4),4)
        cases=0
        for assignments in product(range(4),repeat=6):
            a={i for i,m in enumerate(assignments) if m&1}
            b={i for i,m in enumerate(assignments) if m&2}
            if not a or not b:
                continue
            n=len(a|b)
            def row(p):
                return sorted(n if x in a&b else len(p) for x in p)
            for start in range(max(len(a),len(b)),n+1):
                z=lift(row(a),row(b),start)
                self.assertTrue(start<=z<=n)
                cases+=1
        print("closure states",cases)

    def test_graphs(self):
        trials=0
        for values in product(range(8),repeat=4):
            docs=[[w for w in range(3) if m>>w&1] for m in values]
            tables=[[i for i,row in enumerate(docs) if w in row] for w in range(3)]
            real=[{i}.union(*(tables[w] for w in row)) for i,row in enumerate(docs)]
            prepared=prepare(tables,docs,list(map(len,real)))
            for i,j in combinations(range(4),2):
                if not set(docs[i]).intersection(docs[j]):
                    continue
                z=dict(bounds(i,j,prepared))
                self.assertTrue(z["size"]<=z["lift"]<=z["top1"]<=z["top2"]<=z["top3"])
                self.assertEqual(z["top3"],len(real[i]|real[j]))
                trials+=1
        print("adjacent pairs",trials)

    def test_paired(self):
        data=defaultdict(lambda:defaultdict(Counter))
        n=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            n+=1
            rows=full_path_rows(*graph,path)
            q=Trace(RawBlockIndex(*graph),path,eps,mu,hashes=[bucket(i) for i in range(len(rows))])
            self.assertEqual(q.run(),reference(rows,eps,mu))
            measure(q,data[group,eps])
        self.assertEqual(n,460)
        if os.getenv("A10_COUNTS"):
            with open(os.environ["A10_COUNTS"],"w",encoding="utf8",newline="") as f:
                w=csv.writer(f)
                w.writerow(["group","epsilon","bound",*FIELDS])
                for (group,eps),table in sorted(data.items()):
                    for name,c in sorted(table.items()):
                        w.writerow([group,eps,name,*(c[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
