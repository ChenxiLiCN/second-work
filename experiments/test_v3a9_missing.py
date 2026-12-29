"""Local replay on A5 no_endpoint qualification fallbacks. No timing claims."""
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
from v3a9_overlap import OverlapQuery
from v3a9_missing import completed_counts,ordinary,missing,safe_to_skip

MODES=("full64","full1","miss64","miss1","event","guard","anchor64")
FIELDS="""inputs calls yes reads cross_calls cross_reads checks active_tests marks probes
comparisons skipped_zero skipped_tail anchor_length witness_count wins losses ties
read_savings read_penalty selected""".split()


def check(result,truth,t):
    if not (result.lower<=truth<=result.upper and result.similar==(truth>=t)
            and (result.lower>=t if result.similar else result.upper<t)):
        raise AssertionError((result,truth,t))


class Replay(History,OverlapQuery):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,mode9="fixed",**kwargs)
        self.raw=[sorted(row,key=lambda x:self.members[x][0]) for row in self.postings]
        self.totals={mode:Counter(inputs=1) for mode in MODES}

    def scan(self,i,j,p,t):
        before=self.stats["fallback"]
        answer=super().scan(i,j,p,t)
        if self.stats["fallback"]==before:
            return answer
        ws=self.witnesses[j]
        d=self.degree[j]
        active=self.active_row
        counts=completed_counts(ws,self.raw,self.progress)
        if any(counts[w]!=sum(x not in active for x in self.raw[w]) for w in ws):
            raise AssertionError("prefix did not describe physical postings")
        anchor=max((w for w in ws if counts[w]),key=lambda w:len(self.raw[w]),default=None)
        truth=len(active & self._neighbors(j))
        cross=self.assignment[i]!=self.assignment[j]
        for mode in MODES:
            step=64 if mode.endswith("64") else 1 if mode.endswith("1") else 0
            selected=mode!="guard" or safe_to_skip(self.raw,counts,t)
            if not selected:
                r=ordinary(self.raw,ws,j,active,d,t,64)
            elif mode.startswith("full"):
                r=ordinary(self.raw,ws,j,active,d,t,step)
            else:
                r=missing(self.raw,self.witnesses,counts,active,d,t,step,
                          anchor if mode=="anchor64" else None)
            check(r,truth,t)
            if r.similar!=answer:
                raise AssertionError("changed qualification decision")
            if mode=="full64":
                base=r.reads
            if mode=="miss1":
                every=r.reads
            if mode=="event" and r.reads!=every:
                raise AssertionError("only missing events can move the interval")
            if (mode=="guard" or (mode in ("event","miss64") and not answer)) and r.reads>base:
                raise AssertionError("unexpected extra reads")
            s=self.totals[mode]
            s.update(calls=1,yes=answer,reads=r.reads,selected=int(selected),cross_calls=int(cross),
                     cross_reads=cross*r.reads,checks=r.checks,active_tests=r.active_tests,
                     marks=r.marks,probes=r.probes,comparisons=r.comparisons,
                     skipped_zero=r.skipped_zero,skipped_tail=r.skipped_tail,
                     anchor_length=r.anchor_length,witness_count=len(ws),
                     wins=r.reads<base,losses=r.reads>base,ties=r.reads==base,
                     read_savings=max(0,base-r.reads),read_penalty=max(0,r.reads-base))
        return answer


class Tests(unittest.TestCase):
    def test_early_positive(self):
        # The original discovers all 63 hits at its first checkpoint.
        rows=[list(range(32)),[1,*range(32,95)],[1,*range(63,95)]]
        active=set(range(63))
        c={0:0,1:32,2:32}
        a=ordinary(rows,c,1,active,95,63,64)
        b=missing(rows,None,c,active,95,63,0)
        check(a,63,63)
        check(b,63,63)
        self.assertEqual((a.reads,b.reads),(64,97))
        self.assertFalse(safe_to_skip(rows,c,63))

    def test_guard(self):
        import random
        rng=random.Random(962)
        for _ in range(1200):
            n=rng.randrange(65,250)
            rows=[[1]+sorted(rng.sample(range(2,n),rng.randrange(1,n-1)))
                  for _ in range(rng.randrange(2,9))]
            rows[0].insert(0,0)
            active={0,1}|set(rng.sample(range(2,n),rng.randrange(n-1)))
            union=set().union(*rows)
            c={w:len(set(row)-active) for w,row in enumerate(rows)}
            truth=len(active&union)
            for t in (truth,min(len(union),truth+1),rng.randint(1,len(union))):
                a=ordinary(rows,c,1,active,len(union),t,64)
                check(a,truth,t)
                for step in (0,64):
                    b=missing(rows,None,c,active,len(union),t,step)
                    check(b,truth,t)
                    if not a.similar or safe_to_skip(rows,c,t):
                        self.assertLessEqual(b.reads,a.reads)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            completed_counts([0],[[0,1,2]],{0:(2,2,0)})
        # One outside member repeated twice is still only one distinct miss.
        rows=[[0,1],[1,2,3],[1,2,4]]
        rev=[[w for w,row in enumerate(rows) if x in row] for x in range(5)]
        active={0,1,3,4}
        for anchor in (None,1,2):
            check(missing(rows,rev,{0:0,1:1,2:1},active,5,4,1,anchor),4,4)

    def test_extrema(self):
        # u=0, v=1. Other members can occur in any subset of three postings.
        trials=0
        for masks in product(range(8),repeat=3):
            rows=[[1]+[x for x in (2,3,4) if bits>>(x-2)&1] for bits in masks]
            rows[0].insert(0,0)
            union=set().union(*rows)
            rev=[[w for w,row in enumerate(rows) if x in row] for x in range(5)]
            for a in range(8):
                active={0,1}|{x for x in (2,3,4) if a>>(x-2)&1}
                c={w:len(set(row)-active) for w,row in enumerate(rows)}
                for t in range(1,len(union)+1):
                    for anchor in [None]+[w for w in c if c[w]]:
                        for step in (0,1,2,64):
                            r=missing(rows,rev,c,active,len(union),t,step,anchor)
                            check(r,len(active&union),t)
                            trials+=1
        print("certificates",trials)

    def test_paired(self):
        totals=defaultdict(Counter)
        n=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            n+=1
            rows=full_path_rows(*graph,path)
            q=Replay(RawBlockIndex(*graph),path,eps,mu,hashes=[bucket(i) for i in range(len(rows))])
            self.assertEqual(q.run(),reference(rows,eps,mu))
            for mode,s in q.totals.items():
                self.assertEqual(s["calls"],q.stats["q_exact"])
                self.assertEqual(s["calls"],s["wins"]+s["ties"]+s["losses"])
                self.assertEqual(s["reads"]+s["read_savings"]-s["read_penalty"],
                                 q.totals["full64"]["reads"])
                totals[group,eps,mode].update(s)
        self.assertEqual(n,460)
        if os.getenv("A9_MISSING_CSV"):
            with open(os.environ["A9_MISSING_CSV"],"w",newline="",encoding="utf8") as out:
                writer=csv.writer(out)
                writer.writerow(["group","epsilon","mode",*FIELDS])
                for key,s in sorted(totals.items()):
                    writer.writerow([*key,*(s[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
