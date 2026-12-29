"""A10 probe selection on synthetic inputs. Only the bound uses the full trace."""
from bisect import bisect_left,bisect_right
from collections import Counter,defaultdict
from fractions import Fraction
from functools import lru_cache
from itertools import combinations,product
from math import lcm
import csv
import os
import unittest

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from test_v3a10_anchor import Trace
from test_v3a10_probe import Filtered,bounds,sketch


def collision_order(degree,ids,h):
    # Maximize total separated within-bucket weights d[x]*d[y].
    remain=Counter()
    for x,b in enumerate(h):
        remain[b]+=degree[x]
    order=sorted(range(len(h)),key=lambda x:(-degree[x],ids[x]))
    gain={}
    for x in order:
        remain[h[x]]-=degree[x]
        gain[x]=degree[x]*remain[h[x]]
    return sorted(order,key=lambda x:-gain[x])


def balanced(degree,ids,h,budget):
    # Split at most one extra bit per original bucket. No exact-ID lower bound.
    groups=defaultdict(list)
    for x,b in enumerate(h):
        groups[b].append(x)
    splits=[]
    for b,row in groups.items():
        if len(row)<2:
            continue
        total=[0,0]
        new=[]
        for x in sorted(row,key=lambda x:(-degree[x],ids[x])):
            side=int(total[1]<total[0])
            total[side]+=degree[x]
            if side:
                new.append(x)
        splits.append((-total[0]*total[1],b,new))
    out=h[:]
    for bit,(_,_,row) in enumerate(sorted(splits)[:budget]):
        for x in row:
            out[x]=1024+bit
    return out


def split_sketch(q,h,singletons=False):
    mask=[1<<b for b in h]
    for row in q.postings:
        value=0
        for x in row:
            value|=1<<h[x]
        for x in row:
            mask[x]|=value
    if not singletons:
        return [0]*q.n,mask,q.mass
    # Two logical views of the same words. Global singleton labels identify IDs.
    counts=Counter(h)
    single=sum(1<<b for b,c in counts.items() if c==1)
    outside=[sum(counts[h[x]]!=1 for x in row) for row in q.postings]
    return [v&single for v in mask],[v&~single for v in mask],outside


def oriented(A,B,h,t):
    # Reserve one vertex per previously exclusive bucket.
    right={h[x] for x in B}
    exclusive={h[x] for x in A}-right
    offered=set()
    held=set()
    for x in sorted(A-B):
        if h[x] in exclusive and h[x] not in held:
            held.add(h[x])
        else:
            offered.add(x)
    return len(A)-len(exclusive)-t+1,offered


def certificate(A,B,h,t,post):
    if len(A&B)>=t:
        return t-len(post),(A&B)-set(post)
    return min(oriented(A,B,h,t),oriented(B,A,h,t),key=lambda x:x[0])


def greedy(certificates,order,n):
    # Exact integer scores for capped fractional progress.
    denom=lcm(*(g for g,_ in certificates))
    scores=Counter()
    reverse=defaultdict(list)
    need=[]
    for r,(g,points) in enumerate(certificates):
        need.append(g)
        for x in points:
            scores[x]+=denom//g
            reverse[x].append(r)
    chosen=[]
    for _ in range(n):
        if not scores or max(scores.values())<=0:
            break
        x=max((v for v in order if v not in chosen),key=lambda v:scores[v])
        chosen.append(x)
        for r in reverse[x]:
            need[r]-=1
            if need[r]==0:
                g,points=certificates[r]
                for y in points:
                    scores[y]-=denom//g
        scores[x]=0
    return (chosen+[v for v in order if v not in chosen])[:n]


def pilot(q,h,ids,n,order,limit=64):
    # Implicit list of directed degree-compatible deliveries. No trace or oracle.
    end=[]
    windows=[]
    total=0
    decided=q._seed()|q._initial_noncore()
    for i,ws in enumerate(q.witnesses):
        if i in decided:
            continue
        for w in ws:
            row=q.postings[w]
            a,b=q._window(i,row)
            if b-a>1:
                total+=b-a-1
                windows.append((i,w,a,b))
                end.append(total)
    base=sketch(q.postings,ids,{})
    attempts=min(limit,total)
    seen=set()
    cert=[]
    reads=0
    for pos in range(attempts):
        idx=(2*pos+1)*total//(2*attempts)
        k=bisect_right(end,idx)
        i,w,a,b=windows[k]
        row=q.postings[w]
        off=a+idx-(end[k-1] if k else 0)
        j=row[off+int(off>=bisect_left(row,i,a,b))]
        assert i!=j
        key=min(i,j),max(i,j)
        if key in seen:
            continue
        seen.add(key)
        t=q._required(i,j)
        shared=set(q.witnesses[i]).intersection(q.witnesses[j])
        longest=max(shared,key=lambda v:(q.mass[v],-v))
        lo,_,hi=bounds(i,j,q.degree,shared,base)
        if not lo<t<=hi or min(t-lo,hi-t+1)>n:
            continue
        reads+=q.lengths[i]+q.lengths[j]
        g,points=certificate(q._neighbors(i),q._neighbors(j),h,t,q.postings[longest])
        assert 1<=g<=len(points)
        if g<=n:
            cert.append((g,points))
    return greedy(cert,order,n),Counter(samples=attempts,certs=len(cert),pilot_reads=reads)


@lru_cache(None)
def unit(n):
    return Fraction(1,n)


def upper_weights(A,B,h,t,posts,budget):
    # Per-request fractional upper bound. All accesses here are retrospective.
    weights=Counter()
    if len(A&B)>=t:
        need=t-max(map(len,posts))
        if need<=budget:
            for row in posts:
                cost=t-len(row)
                if cost<=budget:
                    for x in (A&B)-set(row):
                        weights[x]=max(weights[x],unit(cost))
    else:
        need=min(len(a)-len({h[x] for x in a}-{h[x] for x in b})-t+1
                 for a,b in ((A,B),(B,A)))
        for a,b in ((A,B),(B,A)):
            left=Counter(h[x] for x in a-b)
            right=Counter(h[x] for x in b)
            gap=len(a)-len(left.keys()-right.keys())-t+1
            if gap>budget:
                continue
            for x in a-b:
                if left[h[x]]+right[h[x]]>1:
                    weights[x]=max(weights[x],unit(gap))
            for x in b:
                if left[h[x]] and right[h[x]]<=budget:
                    weights[x]=max(weights[x],unit(gap*right[h[x]]))
    return need,weights


def ceiling(q,h,n):
    scores=Counter()
    count=reads=0
    payoff=Counter()
    neighbors=[q._neighbors(i) for i in range(q.n)]
    for i,j,yes,_,back,cost in q.records:
        if not back:
            continue
        posts=[q.postings[w] for w in set(q.witnesses[i]).intersection(q.witnesses[j])]
        g,w=upper_weights(neighbors[i],neighbors[j],h,q._required(i,j),posts,n)
        assert g>0
        if g>n:
            continue
        count+=1
        reads+=cost
        for x,v in w.items():
            scores[x]+=v
            payoff[x]+=v*cost
    def cap(mass,c):
        return min(mass,int(sum(sorted(c.values(),reverse=True)[:n])))
    return Counter(individual=count,individual_reads=reads,joint_bound=cap(count,scores),
                   attribution_bound=cap(reads,payoff))

FIELDS="""inputs budget backend prefix fallback positive negative attributed after_prefix
after_fallback samples certs pilot_reads individual individual_reads joint_bound attribution_bound""".split()


class Tests(unittest.TestCase):
    def test_minimum(self):
        cases=0
        # Endpoints 0,1 and six optional members. The two shared tables may overlap.
        for masks in product(range(3),repeat=6):
            A={0,1}|{x+2 for x,v in enumerate(masks) if v!=0}
            B={0,1}|{x+2 for x,v in enumerate(masks) if v!=1}
            C=A&B
            tables=[{0,1},{0,1}|{x for x in C if x%3==1}]
            h=[0,1,2,0,1,2,3,3]
            def interval(S):
                z=len(S&C)
                lower=z+max(len(row-S) for row in tables)
                upper=min(len(a)-len(S&(a-b))-len({h[x] for x in a-S}-{h[x] for x in b-S})
                          for a,b in ((A,B),(B,A)))
                return lower,upper
            lo,hi=interval(set())
            for t in range(lo+1,hi+1):
                g,points=certificate(A,B,h,t,max(tables,key=len))
                need,w=upper_weights(A,B,h,t,tables,8)
                self.assertEqual(g,need)
                self.assertGreaterEqual(len(points),g)
                chosen=set(sorted(points)[:g])
                l,u=interval(chosen)
                self.assertTrue(l>=t or u<t)
                for mask in range(256):
                    S={x for x in range(8) if (mask>>x)&1}
                    l,u=interval(S)
                    self.assertTrue(l<=len(C)<=u)
                    if l>=t or u<t:
                        self.assertGreaterEqual(len(S),g)
                        self.assertGreaterEqual(sum(w[x] for x in S),1)
                cases+=1
        self.assertGreater(cases,0)
        print("minimum-budget cases",cases)

    def test_collision(self):
        tested=0
        for degree in product((1,2,4),repeat=5):
            h=[0,1,1,0,0]
            order=collision_order(degree,list(range(5)),h)
            def score(S):
                return sum(degree[i]*degree[j] for i,j in combinations(range(5),2)
                           if h[i]==h[j] and (i in S or j in S))
            for k in range(6):
                self.assertEqual(score(order[:k]),max(map(score,combinations(range(5),k))))
                tested+=1
        print("collision allocations",tested)

    def test_paired(self):
        totals=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            count+=1
            index=RawBlockIndex(*graph)
            def query(cls):
                targets=graph[0][ord(path[0])-ord("A")]
                return cls(index,path,eps,mu,hashes=[bucket(i) for i in range(targets)])
            q=query(Trace)
            ids=[row[0] for row in q.members]
            h=[bucket(v) for v in ids]
            n=min(64,q.n//4)
            degree=sorted(range(q.n),key=lambda x:(-q.degree[x],ids[x]))
            ranked=collision_order(q.degree,ids,h)
            trial,info=pilot(q,h,ids,n,ranked)
            choices=dict(degree=degree[:n],collision=ranked[:n],pilot=trial)
            sets={mode:sketch(q.postings,ids,{x:z for z,x in enumerate(S)})
                  for mode,S in choices.items()}
            split=balanced(q.degree,ids,h,n)
            sets["split"]=split_sketch(q,split)
            sets["single0"]=split_sketch(q,h,True)
            sets["split_single"]=split_sketch(q,split,True)
            truth=reference(full_path_rows(*graph,path),eps,mu)
            self.assertEqual(q.run(),truth)
            caps=ceiling(q,h,n)
            for mode,sk in sets.items():
                a=query(Filtered)
                a.sk=sk
                self.assertEqual(a.run(),truth)
                self.assertEqual(a.trace,q.trace)
                yes=no=credited=0
                for i,j,answer,_,back,cost in q.records:
                    if not back:
                        continue
                    shared=set(q.witnesses[i]).intersection(q.witnesses[j])
                    l,_,u=bounds(i,j,q.degree,shared,sk)
                    t=q._required(i,j)
                    if l>=t or u<t:
                        yes+=int(answer)
                        no+=int(not answer)
                        credited+=cost
                self.assertEqual(a.stats["resolved"],yes+no)
                self.assertTrue(0<=q.stats["q_reads"]-a.stats["q_reads"]<=credited)
                s=totals[group,eps,mode]
                s.update(inputs=1,budget=0 if mode=="single0" else n,backend=q.stats["predicate_qualify"],
                         prefix=q.stats["q_reads"],fallback=q.stats["q_exact"],
                         positive=yes,negative=no,attributed=credited,
                         after_prefix=a.stats["q_reads"],after_fallback=a.stats["q_exact"])
                if mode=="single0":
                    self.assertEqual(no,0)
                if mode in choices:
                    self.assertLessEqual(yes+no,caps["joint_bound"])
                    self.assertLessEqual(credited,caps["attribution_bound"])
                    s.update(caps)
                if mode=="pilot":
                    s.update(info)
        self.assertEqual(count,460)
        if os.getenv("A10_SELECTION"):
            with open(os.environ["A10_SELECTION"],"w",encoding="utf8",newline="") as f:
                writer=csv.writer(f)
                writer.writerow(["group","epsilon","mode",*FIELDS])
                for k,s in sorted(totals.items()):
                    writer.writerow([*k,*(s[key] if k[-1] in ("degree","collision","pilot") or key not in FIELDS[-4:] else ""
                                          for key in FIELDS)])


if __name__=="__main__":
    unittest.main()
