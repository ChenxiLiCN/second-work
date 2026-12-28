"""Independent projection and word-packing checks for the A8 opportunity tool."""
from collections import Counter,defaultdict
from itertools import combinations
import csv
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import (cluster_part,execute,full_path_rows,read_result,read_roles,
                             reference,write_hin)
from test_factor_class_model import posting_graph
import run_server_v3a8 as suite


def direct_counts(graph,rows,path):
    """Build the half-path sets independently, then count minority pairs."""
    types=[ord(x)-65 for x in path.split("-")]
    half=types[:len(types)//2+1]
    n,m=graph[0][half[0]],graph[0][half[-1]]
    adj=defaultdict(set)
    for a,b,pairs in graph[1]:
        for i,j in pairs:
            adj[a,b,i].add(j)
            adj[b,a,j].add(i)
    tables=[set() for _ in range(m)]
    witnesses=[set() for _ in range(n)]
    for i in range(n):
        frontier={i}
        for a,b in zip(half,half[1:]):
            frontier={v for u in frontier for v in adj[a,b,u]}
        witnesses[i]=frontier
        for w in frontier:
            tables[w].add(i)
    groups=defaultdict(list)
    for i in sorted(range(n),key=lambda x:(len(rows[x]),x)):
        if witnesses[i]:
            groups[min(witnesses[i],key=lambda w:(-len(tables[w]),w))].append(i)
    stats=Counter()
    for members in groups.values():
        g=len(members)
        if g<2:
            continue
        stats["groups"]+=1
        stats["vertices"]+=g
        common=set.intersection(*(witnesses[i] for i in members))
        base=set.union(*(tables[w] for w in common))
        stats["common_read"]+=sum(len(tables[w]) for w in common)
        stats["common_size"]+=len(base)
        stats["universe"]+=len(set.union(*(rows[i] for i in members)))
        stats["union_read"]+=sum(len(tables[w]) for w in
                                 set.union(*(witnesses[i] for i in members))-common)
        stats["external_read"]+=sum(len(tables[w]) for i in members for w in witnesses[i]-common)
        for start in range(0,g,64):
            block=set.union(*(witnesses[i] for i in members[start:start+64]))
            stats["packed_read"]+=sum(len(tables[w]) for w in block-common)
        support=defaultdict(set)
        for i in members:
            for x in rows[i]-base:
                support[x].add(i)
        losses=Counter()
        for s in support.values():
            stats["support"]+=len(s)
            stats["unique_columns"]+=len(s)==1
            if len(s)*2>g:
                stats["dense_columns"]+=1
                s=set(members)-s
                losses.update(s)
            stats["minority_ids"]+=len(s)
            stats["singletons"]+=len(s)==1
            stats["exception_pairs"]+=sum(1 for _ in combinations(s,2))
        stats["class_square"]+=len({losses[i] for i in members})**2
    return stats


@unittest.skipUnless(os.getenv("A8_BIN_DIR"),"build A8 and the no_endpoint control")
class A8Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A8_BIN_DIR"]).resolve()

    def check(self,graph,eps="0.9",path="A-B-A",prepared=False):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            rows=full_path_rows(*graph,path)
            truth=reference(rows,eps,5)
            write_hin(case/"raw",*graph)
            builder="bri_build_core_index" if prepared else "bri_build_index"
            index=case/"graph.bri"
            execute([suite.exe(self.bins,builder),case/"raw",index],case/"build.log")
            logs={}
            for arm in ("control","audit"):
                out=case/arm
                log=case/(arm+".log")
                try:
                    execute(suite.command(self.bins,arm,index,path,eps,out),log)
                except RuntimeError:
                    self.fail(log.read_text(encoding="utf-8"))
                logs[arm]=suite.fields(log)
                self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(rows)),cluster_part(truth))
                roles=read_roles(out/f"roles-{eps}-5.txt",len(rows))
                self.assertEqual(roles["roles"],truth["roles"])
                self.assertEqual(roles["memberships"],truth["memberships"])
            with (case/"audit"/"groups.tsv").open(encoding="utf8") as f:
                records=list(csv.DictReader(f,delimiter="\t"))
            groups=suite.validate(logs["control"],logs["audit"],records)
            for key,value in direct_counts(graph,rows,path).items():
                self.assertEqual(int(groups["all"][key]),value,(key,graph[0],eps))
            return groups,logs["audit"]

    def test_extremes(self):
        for n in (12,64,65,128):
            for shared in (False,True):
                graph=posting_graph(n+1 if shared else 2*n,
                              [range(n)]+[[i,n if shared else n+i] for i in range(n)])
                groups,log=self.check(graph,"1",prepared=shared)
                self.assertEqual(int(groups["all"]["cheap_core"]),n if shared else 0)
                self.assertEqual(int(groups["all"]["cheap_noncore"]),0 if shared else n)
                self.assertEqual(int(groups["all"]["exception_pairs"]),0)
                if not shared:
                    self.assertEqual(log["q_pairs"],groups["all"]["in_pairs"])
                    self.assertEqual(int(groups["all"]["isolated"]),n)
                    self.assertEqual(int(groups["all"]["one_noncore"]),n)
                else:
                    self.assertEqual(int(groups["all"]["one_core"]),n)

    def test_words(self):
        rng=random.Random(20261228)
        for n in (63,64,65,133):
            half=n//2
            postings=[list(range(n)),list(range(n))]
            for j,num in enumerate((1,2,half,half+1,n-2,n-1,n)):
                for i in rng.sample(range(n),num):
                    postings.append([i,n+j])
            postings.extend([[0,n],[0,n]])
            postings.append([*range(0,n,3),n+7,n+8])
            self.check(posting_graph(n+9,postings),"1",prepared=n%2==0)
        for k in (2,5,12):
            pairs=[(x,w) for x in range(128) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9"):
                self.check(([128,64],[(0,1,pairs+pairs[:3])]),eps,prepared=k==5)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                    (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                    "0.7","A-B-C-B-A")
        self.check(posting_graph(9,[]))
        self.check(posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]]),"0.4")

    @unittest.skipUnless(os.getenv("A8_LOCAL_CSV"),"optional 460 input study")
    def test_paired(self):
        from test_v3a5_capacity import paired
        by_case=defaultdict(Counter)
        count=0
        for label,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            groups,log=self.check(graph,eps,path,prepared=count%2==0)
            for key,r in groups.items():
                c=by_case[label,eps,key]
                c["inputs"]+=1
                c.update({k:int(v) for k,v in r.items() if k not in suite.NAMES})
                c.update({k:int(log[k]) for k in suite.TRACE})
            count+=1
        self.assertEqual(count,460)
        keys=list(next(iter(by_case.values())))
        with Path(os.environ["A8_LOCAL_CSV"]).open("w",newline="",encoding="utf8") as f:
            w=csv.writer(f)
            w.writerow(["group","epsilon","scope",*keys])
            for label,c in sorted(by_case.items()):
                w.writerow([*label,*(c[k] for k in keys)])

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            graph=posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]])
            write_hin(case/"raw",*graph)
            index=case/"base.bri"
            execute([suite.exe(self.bins,"bri_build_index"),case/"raw",index],case/"build.log")
            execute(suite.command(self.bins,"control",index,"A-B-A","0.4",case/"base"),case/"a.log")
            source=dict(index=case,index_hashes={"base.bri":suite.digest(index)},
                        reference=suite.hashes(case/"base","0.4"))
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(suite.fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp)), \
                 patch.dict(suite.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
                 patch.object(suite,"find_source",return_value=(case,dict(toy=source))), \
                 patch.object(suite,"build_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
            with tarfile.open(next(case.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                self.assertTrue(json.load(arc.extractfile(names["status.json"]))["all_passed"])
                for f in ("trace.tsv","groups.tsv","bands.tsv"):
                    self.assertIn(f,names)
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))


if __name__=="__main__":
    unittest.main()
