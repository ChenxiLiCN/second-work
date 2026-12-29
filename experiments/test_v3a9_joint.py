"""Proof checks for the A9 missing-count interval. No changes to the query runner."""
from collections import Counter,defaultdict
import csv
from itertools import product
import os
import unittest
from typing import NamedTuple

from audit_semantics import full_path_rows,reference
from block_candidate_model import RawBlockIndex
from test_v3a4_bounds import History
from test_v3a5_capacity import paired
from test_v3a6_cpp import bucket
from v3a9_overlap import Cell,OverlapQuery
from v3a9_missing import completed_counts,missing


class Term(NamedTuple):
    w:int
    m:int
    capacity:int
    hits:int
    lo:int
    hi:int


def terms(cells,rows,counts,shared):
    result=[]
    had_common=False
    for w,cell in cells.items():
        common=w in shared
        n=len(rows[w])-1-int(common)
        b=cell.b-int(common and not had_common)
        had_common|=common
        m=counts[w]
        assert 0<=b<=n and 0<=m<=n
        result.append(Term(w,m,b,n-m,max(0,m-(n-b)),min(m,b)))
    return result


def fold(items,local):
    lo=hi=size=0
    for a,(l,u) in zip(items,local):
        size+=a.capacity
        lo=max(lo+l,a.m)
        hi=min(hi+u,size-a.hits)
        assert lo<=hi
    return lo,hi


def run(items,rows,active,k,verify=False):
    """Return similarity, raw reads, missing events. k is the allowed miss count."""
    local=[(a.lo,a.hi) for a in items]
    low,high=fold(items,local)
    lower=sum(a.lo for a in items)
    upper=sum(a.hi for a in items)
    if low>k or high<=k:
        return high<=k,0,0
    seen=set()
    reads=events=0
    for i,a in enumerate(items):
        if not a.hi:
            continue
        fresh=repeat=0
        l,u=a.lo,a.hi
        for x in rows[a.w]:
            reads+=1
            if x in active:
                continue
            events+=1
            if x in seen:
                repeat+=1
                if a.m-repeat<u:
                    u-=1
                    upper-=1
            else:
                seen.add(x)
                fresh+=1
                if fresh>l:
                    l+=1
                    lower+=1
            assert fresh<=u and l<=u
            if verify:
                local[i]=(l,u)
                assert fold(items,local)==(max(low,lower),min(high,upper))
            if lower>k or upper<=k:
                return upper<=k,reads,events
            if fresh==u:
                break
        assert fresh==l==u
    raise AssertionError("exact count must decide")


def refine(items,cells,active,k):
    # Optional oracle for complete, short lists. Apply only to unresolved cells.
    out=list(items)
    probes=0
    lo,hi=fold(items,[(a.lo,a.hi) for a in items])
    if lo>k or hi<=k:
        return out,probes
    lo=sum(a.lo for a in items)
    hi=sum(a.hi for a in items)
    for i,a in enumerate(items):
        c=cells[a.w]
        if a.lo==a.hi or c.ids is None:
            continue
        probes+=len(c.ids)
        z=sum(x not in active for x in c.ids)
        if c.duplicate:
            z=a.m-z
        assert a.lo<=z<=a.hi
        out[i]=a._replace(lo=z,hi=z)
        lo+=z-a.lo
        hi-=a.hi-z
        if lo>k or hi<=k:
            break
    return out,probes


def build(order,rows,j):
    # Reference only. Recompute the partition in the intended stream order.
    result={}
    seen={j}
    for w in order:
        new=set(rows[w])-seen
        old=(set(rows[w])&seen)-{j}
        short=old if len(old)<len(new) else new
        result[w]=Cell(len(new),tuple(short) if len(short)<=4 else None,len(old)<len(new))
        seen.update(new)
    return result


MODES=("event","ordered_event","gate","ordered_gate","joint","joint4",
       "aligned_gate","aligned","aligned_gate4","aligned4")
FIELDS="inputs calls accepted scans reads cross_reads events id_probes lost_pairs lost_reads".split()
BUILD_FIELDS="""inputs rows recurring event_reads available_reads separate_pass
first_complete_reads first_extra later_savings oracle_rows oracle_savings
second_reads second_rows threshold_reads threshold_rows optimal_reads""".split()


class Replay(History,OverlapQuery):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,mode9="fixed",**kwargs)
        self.raw=[sorted(row,key=lambda x:self.members[x][0]) for row in self.postings]
        self.cells={}
        self.aligned={}
        self.totals={mode:Counter(inputs=1) for mode in MODES}
        self.costs=defaultdict(list)

    def construction(self):
        """Counterfactual: pay for one full physical scan on the first request.
        This does not assume any prior source construction or cache hits.
        """
        result=Counter(inputs=1)
        for j,calls in self.costs.items():
            volume=sum(len(self.raw[w]) for w in self.witnesses[j])
            original=sum(x for x,y in calls)
            available=sum(y for x,y in calls)
            cost=volume-calls[0][0]
            saved=sum(x-y for x,y in calls[1:])
            assert cost>=0 and saved>=0
            prefix=0
            suffix=available
            threshold=second=best=original
            bought=False
            for pos,(x,y) in enumerate(calls):
                assert 0<=y<=x<=volume
                suffix-=y
                pay=prefix+volume+suffix
                best=min(best,pay)
                if pos==1:
                    second=pay
                if not bought and prefix>=volume:
                    threshold=pay
                    bought=True
                prefix+=x
            assert best<=threshold<=3*best
            result.update(rows=1,recurring=int(len(calls)>1),event_reads=original,
                          second_reads=second,second_rows=int(len(calls)>1),
                          threshold_reads=threshold,threshold_rows=int(bought),optimal_reads=best,
                          available_reads=available,separate_pass=volume,
                          first_complete_reads=original+cost-saved,first_extra=cost,
                          later_savings=saved,oracle_rows=int(saved>cost),
                          oracle_savings=max(0,saved-cost))
        return result

    def scan(self,i,j,p,t):
        before=self.stats["fallback"]
        answer=super().scan(i,j,p,t)
        if self.stats["fallback"]==before:
            return answer
        if j not in self.cells:
            order=sorted(self.witnesses[j],key=lambda w:(-self.mass[w],w))
            self.cells[j]=build(order,self.raw,j)
            self.aligned[j]=build(self.witnesses[j],self.raw,j)
        active=self.active_row
        d=self.degree[j]
        k=d-t
        counts=completed_counts(self.witnesses[j],self.raw,self.progress)
        row=self.cells[j]
        items=terms(row,self.raw,counts,p.shared)
        assert sum(a.capacity for a in items)==d-2
        ordered={w:counts[w] for w in row}
        stats={}
        for mode,order in (("event",counts),("ordered_event",ordered)):
            r=missing(self.raw,None,order,active,d,t,0)
            stats[mode]=(r.similar,r.reads,r.marks)
        low,high=fold(items,[(a.lo,a.hi) for a in items])
        for label,key in (("gate","event"),("ordered_gate","ordered_event")):
            stats[label]=(high<=k,0,0) if low>k or high<=k else stats[key]
        stats["joint"]=run(items,self.raw,active,k)
        tight,probes=refine(items,row,active,k)
        stats["joint4"]=run(tight,self.raw,active,k)
        assert stats["joint4"][1]<=stats["joint"][1]<=stats["ordered_gate"][1]
        same=terms(self.aligned[j],self.raw,counts,p.shared)
        exact,other=refine(same,self.aligned[j],active,k)
        for mode,values in (("aligned",same),("aligned4",exact)):
            low,high=fold(values,[(a.lo,a.hi) for a in values])
            label="aligned_gate4" if mode=="aligned4" else "aligned_gate"
            stats[label]=(high<=k,0,0) if low>k or high<=k else stats["event"]
            stats[mode]=run(values,self.raw,active,k,verify=True)
            assert stats[mode][1]<=stats[label][1]<=stats["event"][1]
        assert stats["aligned4"][1]<=stats["aligned"][1]
        self.costs[j].append((stats["event"][1],stats["aligned4"][1]))
        for mode,(yes,reads,marks) in stats.items():
            assert yes==answer
            extra=max(0,reads-stats["event"][1])
            self.totals[mode].update(calls=1,accepted=int(yes),scans=int(reads>0),
                reads=reads,cross_reads=reads*(self.assignment[i]!=self.assignment[j]),
                events=marks,id_probes=probes if mode=="joint4" else other if mode.endswith("4") else 0,
                lost_pairs=int(extra>0),lost_reads=extra)
        return answer

class Tests(unittest.TestCase):
    def test_known_size_still_needs_ids(self):
        # The first missing identity (2) is needed to classify the second one.
        rows=[[1,2,3],[1,2,4],[0,1]]
        active={0,1,3,4}
        items=[Term(0,1,2,1,1,1),Term(1,1,1,1,0,1),Term(2,0,0,0,0,0)]
        self.assertEqual(run(items,rows,active,1,True),(True,4,2))

    def test_exhaustive(self):
        trials=0
        for masks in product(range(16),repeat=3):
            # Raw bit zero selects u. v occurs in every posting.
            if not any(m&1 for m in masks):
                continue
            rows=[[1]+[x for pos,x in enumerate((0,2,3,4)) if m>>pos&1] for m in masks]
            shared={w for w in range(3) if 0 in rows[w]}
            forced=set().union(*(rows[w] for w in shared))
            union={1}
            cells={}
            for w in sorted(range(3),key=lambda w:(-len(rows[w]),w)):
                new=set(rows[w])-union
                old=(set(rows[w])&union)-{1}
                cells[w]=Cell(len(new),tuple(new if len(new)<=len(old) else old),len(old)<len(new))
                union.update(new)
            free=sorted(union-forced)
            for bits in range(1<<len(free)):
                active=forced|{x for p,x in enumerate(free) if bits>>p&1}
                c={w:len(set(rows[w])-active) for w in cells}
                items=terms(cells,rows,c,shared)
                for k in range(len(union)-1):
                    want=len(union-active)<=k
                    baseline=missing(rows,None,c,active,len(union),len(union)-k,0)
                    ans,n,_=run(items,rows,active,k,True)
                    self.assertEqual(ans,want)
                    self.assertLessEqual(n,baseline.reads)
                    exact,_=refine(items,cells,active,k)
                    self.assertEqual(run(exact,rows,active,k,True),(want,0,0))
                    trials+=1
        print("threshold instances",trials)

    def test_paired(self):
        totals=defaultdict(Counter)
        build_totals=defaultdict(Counter)
        n=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            n+=1
            rows=full_path_rows(*graph,path)
            q=Replay(RawBlockIndex(*graph),path,eps,mu,hashes=[bucket(i) for i in range(len(rows))])
            self.assertEqual(q.run(),reference(rows,eps,mu))
            build_cost=q.construction()
            self.assertEqual(build_cost["event_reads"],q.totals["event"]["reads"])
            self.assertEqual(build_cost["available_reads"],q.totals["aligned4"]["reads"])
            build_totals[group,eps].update(build_cost)
            for mode,s in q.totals.items():
                self.assertEqual(s["calls"],q.stats["q_exact"])
                totals[group,eps,mode].update(s)
        self.assertEqual(n,460)
        if os.getenv("A9_JOINT_CSV"):
            with open(os.environ["A9_JOINT_CSV"],"w",newline="",encoding="utf8") as out:
                writer=csv.writer(out)
                writer.writerow(["group","epsilon","mode",*FIELDS])
                for key,s in sorted(totals.items()):
                    writer.writerow([*key,*(s[k] for k in FIELDS)])
        if os.getenv("A9_BUILD_CSV"):
            with open(os.environ["A9_BUILD_CSV"],"w",newline="",encoding="utf8") as out:
                writer=csv.writer(out)
                writer.writerow(["group","epsilon",*BUILD_FIELDS])
                for key,s in sorted(build_totals.items()):
                    writer.writerow([*key,*(s[k] for k in BUILD_FIELDS)])


if __name__=="__main__":
    unittest.main()
