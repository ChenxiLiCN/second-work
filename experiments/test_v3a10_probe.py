"""A10 exact probe subset + residual bucket masks. Qualification trace only."""
from bisect import bisect_left
from collections import Counter,defaultdict
from itertools import product
import csv
import os
import unittest

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from test_v3a10_anchor import Trace


def sketch(postings,ids,selected):
    n=len(ids)
    s=[1<<selected[x] if x in selected else 0 for x in range(n)]
    h=[0 if x in selected else 1<<bucket(ids[x]) for x in range(n)]
    one,two=s[:],h[:]
    outside=[]
    for row in postings:
        a=b=0
        for x in row:
            a|=one[x]
            b|=two[x]
        outside.append(len(row)-a.bit_count())
        for x in row:
            s[x]|=a
            h[x]|=b
    return s,h,outside


def bounds(i,j,d,shared,sk):
    s,h,out=sk
    exact=(s[i]&s[j]).bit_count()
    left=d[i]-s[i].bit_count()
    right=d[j]-s[j].bit_count()
    lo=exact+max(out[w] for w in shared)
    probe=exact+min(left,right)
    hi=exact+min(left-(h[i]&~h[j]).bit_count(),
                                    right-(h[j]&~h[i]).bit_count())
    return lo,probe,hi


def block(i,vs,d,required,sk,w):
    # Conservative certificate for compatible ordered candidates in a posting.
    s,_,out=sk
    both=either=s[vs[0]]
    max_rest=0
    for j in vs:
        both&=s[j]
        either|=s[j]
        max_rest=max(max_rest,d[j]-s[j].bit_count())
    if (s[i]&both).bit_count()+out[w]>=required(i,vs[-1]):
        return True
    if (s[i]&either).bit_count()+min(max_rest,d[i]-s[i].bit_count())<required(i,vs[0]):
        return False
    return None


FIELDS="""inputs selected pairs masks backend reads positive negative old_mask_yes
probe_no split_no pos_reads neg_reads remaining blocks block_pairs block_yes block_no""".split()


class Filtered(Trace):
    """Allow the additional proofs to replace a qualification prefix request."""
    def scan(self,i,j,p,t):
        lo,_,hi=bounds(i,j,self.degree,p.shared,self.sk)
        if lo>=t or hi<t:
            self.stats["resolved"]+=1
            return lo>=t
        return super().scan(i,j,p,t)


def measure(q,limit,s):
    ids=[row[0] for row in q.members]
    take=min(limit,q.n//4)
    order=sorted(range(q.n),key=lambda i:(-q.degree[i],ids[i]))
    sk=sketch(q.postings,ids,{x:k for k,x in enumerate(order[:take])})
    orig=sketch(q.postings,ids,{})
    s.update(inputs=1,selected=take)
    calls={}
    for i,j,yes,mask,back,reads in q.records:
        shared=set(q.witnesses[i]).intersection(q.witnesses[j])
        lo,probe,hi=bounds(i,j,q.degree,shared,sk)
        old=bounds(i,j,q.degree,shared,orig)[2]
        assert lo<=hi<=old
        t=q._required(i,j)
        assert not (lo>=t and not yes or hi<t and yes)
        if mask:
            assert (old>=t)==bool(back)
        s.update(pairs=1,masks=mask,backend=back,reads=reads,
                 positive=back*(lo>=t),negative=back*(hi<t),
                 old_mask_yes=mask*(lo>=t),probe_no=mask*(probe<t),split_no=mask*(hi<t),
                 pos_reads=reads*(lo>=t),neg_reads=reads*(hi<t),
                 remaining=back*(lo<t<=hi))
        calls[i,j]=yes
    # Only full, aligned four-entry posting blocks reached by four first
    # decisions. Repeated copies in different postings are intentionally separate.
    visited=set()
    for i,j in calls:
        for w in set(q.witnesses[i]).intersection(q.witnesses[j]):
            row=q.postings[w]
            offset=bisect_left(row,j)//4*4
            key=(i,w,offset)
            if key in visited:
                continue
            visited.add(key)
            vs=row[offset:offset+4]
            if len(vs)!=4 or any((i,x) not in calls for x in vs):
                continue
            result=block(i,vs,q.degree,q._required,sk,w)
            if result is not None:
                assert all(calls[i,x]==result for x in vs)
            s.update(blocks=1,block_pairs=4,block_yes=int(result is True),block_no=int(result is False))
    return sk


class Tests(unittest.TestCase):
    def test_exhaustive(self):
        trials=0
        # Deliberately collide pairs of different IDs.
        for masks in product(range(8),repeat=4):
            tables=[[i for i,m in enumerate(masks) if m>>w&1] for w in range(3)]
            rows=[{i}.union(*(row for row in tables if i in row)) for i in range(4)]
            degree=list(map(len,rows))
            for bits in range(16):
                sk=sketch(tables,[0,0,1,1],{x:x for x in range(4) if bits>>x&1})
                for i in range(4):
                    for j in rows[i]:
                        if j<=i:
                            continue
                        shared=[w for w,r in enumerate(tables) if i in r and j in r]
                        lo,mid,hi=bounds(i,j,degree,shared,sk)
                        self.assertTrue(lo<=len(rows[i]&rows[j])<=hi<=mid)
                        trials+=1
        print("probe cases",trials)

    def test_paired(self):
        totals=defaultdict(Counter)
        n=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            n+=1
            rows=full_path_rows(*graph,path)
            q=Trace(RawBlockIndex(*graph),path,eps,mu,hashes=[bucket(i) for i in range(len(rows))])
            self.assertEqual(q.run(),reference(rows,eps,mu))
            last=None
            for cap in (16,64,256):
                s=totals[group,eps,cap]
                before=s["positive"]+s["negative"]
                sk=measure(q,cap,s)
                if last!=min(cap,q.n//4):
                    trial=Filtered(RawBlockIndex(*graph),path,eps,mu,
                                   hashes=[bucket(i) for i in range(len(rows))])
                    trial.sk=sk
                    self.assertEqual(trial.run(),q.result)
                    self.assertEqual(trial.trace,q.trace)
                    last=min(cap,q.n//4)
                self.assertEqual(trial.stats["resolved"],s["positive"]+s["negative"]-before)
                self.assertLessEqual(trial.stats["q_reads"],q.stats["q_reads"])
                s.update(after_reads=trial.stats["q_reads"],before_full=q.stats["q_exact"],
                         after_full=trial.stats["q_exact"])
        self.assertEqual(n,460)
        if os.getenv("A10_PROBES"):
            with open(os.environ["A10_PROBES"],"w",encoding="utf8",newline="") as f:
                w=csv.writer(f)
                keys=FIELDS+["after_reads","before_full","after_full"]
                w.writerow(["group","epsilon","cap",*keys])
                for key,s in sorted(totals.items()):
                    w.writerow([*key,*(s[k] for k in keys)])


if __name__=="__main__":
    unittest.main()
