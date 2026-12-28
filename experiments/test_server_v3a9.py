"""Local CLI and replay controls. Optional 460-case audit uses both cache modes."""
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
import run_server_v3a9 as suite



def sizes(graph,path):
    steps=[ord(x)-65 for x in path.split("-")]
    half=steps[:len(steps)//2+1]
    adj=defaultdict(set)
    for a,b,pairs in graph[1]:
        for i,j in pairs:
            adj[a,b,i].add(j)
            adj[b,a,j].add(i)
    tables=defaultdict(set)
    inputs=[]
    for v in range(graph[0][half[0]]):
        frontier={v}
        for a,b in zip(half,half[1:]):
            frontier={y for x in frontier for y in adj[a,b,x]}
        inputs.append(frontier)
        for w in frontier:
            tables[w].add(v)
    counts=Counter()
    for v,row in enumerate(inputs):
        done={v}
        for w in sorted(row,key=lambda w:(-len(tables[w]),w)):
            new=tables[w]-done
            overlap=(tables[w]&done)-{v}
            counts[min(len(new),len(overlap))]+=1
            done.update(new)
    return counts


@unittest.skipUnless(os.getenv("A9_BIN_DIR"),"build diagnose_v3a9 and the no_endpoint control")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A9_BIN_DIR"]).resolve()

    def check(self,graph,eps,path="A-B-A",prepared=False):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            rows=full_path_rows(*graph,path)
            truth=reference(rows,eps,5)
            write_hin(case/"raw",*graph)
            builder="bri_build_core_index" if prepared else "bri_build_index"
            index=case/"graph.bri"
            execute([suite.exe(self.bins,builder),case/"raw",index],case/"build.log")
            logs,results={},{}
            for arm in ("control","audit","zero"):
                out=case/arm
                log=case/(arm+".log")
                try:
                    execute(suite.command(self.bins,arm,index,path,eps,out),log)
                except RuntimeError:
                    self.fail(log.read_text(encoding="utf8"))
                logs[arm]=suite.fields(log)
                self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(rows)),cluster_part(truth))
                roles=read_roles(out/f"roles-{eps}-5.txt",len(rows))
                self.assertEqual(roles["roles"],truth["roles"])
                self.assertEqual(roles["memberships"],truth["memberships"])
                if arm=="control":
                    continue
                data,dist=suite.read_tables(out)
                result=suite.validate(logs["control"] if arm=="audit" else None,logs[arm],data,dist)
                counts=sizes(graph,path)
                for cap in (1,2,4,8,10**10):
                    name="exact" if cap>8 else "ids"+str(cap)
                    self.assertEqual(result["all",name]["ids"],sum(x*f for x,f in counts.items() if x<=cap))
                results[arm]=result
            return results,logs

    def test_routes(self):
        self.check(posting_graph(8,[]),"1")
        self.check(posting_graph(8,[range(8),range(8)]),"1")
        self.check(posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]]),"0.4")
        rng=random.Random(12)
        pairs=[(x,w) for x in range(128) for w in rng.sample(range(64),12)]
        results,logs=self.check(([128,64],[(0,1,pairs+pairs[:3])]),"0.9",prepared=True)
        z=results["zero"]
        self.assertGreater(z["all","ids4"]["avoided_fallback"],0)
        self.assertGreater(z["all","ids8"]["avoided_fallback"],z["all","ids4"]["avoided_fallback"])
        self.assertGreater(z["all","stream4"]["eligible"],0)
        self.assertEqual(z["all","right4"]["eligible"],0)
        for key in ("a9_stream_complete","a9_stream_distinct_only","a9_stream_partial",
                    "a9_stream_again","a9_unbounded_rebuilds","a9_zero_skipped"):
            self.assertGreater(int(logs["zero"][key]),0,key)
        for k in (2,5,12):
            pairs=[(x,w) for x in range(160) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9","1"):
                self.check(([160,64],[(0,1,pairs)]),eps)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                    (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                    "0.7","A-B-C-B-A")

    @unittest.skipUnless(os.getenv("A9_LOCAL_CSV"),"optional local paired run")
    def test_paired(self):
        from test_v3a5_capacity import paired
        total=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            data,logs=self.check(graph,eps,path,count%2==0)
            for arm in ("audit","zero"):
                for (scope,mode),r in data[arm].items():
                    c=total[group,eps,arm,scope,mode]
                    c.update(r)
                    c["inputs"]+=1
                    c.update({k:int(v) for k,v in logs[arm].items() if k.startswith("a9_")})
            count+=1
        self.assertEqual(count,460)
        keys=list(next(iter(total.values())))
        with Path(os.environ["A9_LOCAL_CSV"]).open("w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            w.writerow(["group","epsilon","cache","scope","mode",*keys])
            for label,c in sorted(total.items()):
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
                for f in ("trace.tsv","replay.tsv","distribution.tsv"):
                    self.assertIn(f,names)
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))


if __name__=="__main__":
    unittest.main()
