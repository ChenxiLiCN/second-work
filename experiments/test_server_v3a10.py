"""Local CLI and replay controls. Optional 460-case audit uses both cache modes."""
from collections import Counter,defaultdict
from run_server_ablation import fields
from block_candidate_model import RawBlockIndex
from test_v3a10_selection import (Trace,balanced,collision_order,sketch,bounds,split_sketch,bucket)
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
import run_server_v3a10 as suite



def reference_counts(graph,path,eps,truth):
    q=Trace(RawBlockIndex(*graph),path,eps,5,hashes=[bucket(i) for i in range(len(truth["roles"]))])
    if q.run()!=truth:
        raise AssertionError("projection mismatch in Python trace")
    ids=[x[0] for x in q.members]
    h=[bucket(i) for i in ids]
    n=min(64,q.n//4)
    layouts={"fixed":sketch(q.postings,ids,{})}
    for name,order in (("degree",sorted(range(q.n),key=lambda i:(-q.degree[i],ids[i]))),
                       ("collision",collision_order(q.degree,ids,h))):
        layouts[name]=sketch(q.postings,ids,{x:i for i,x in enumerate(order[:n])})
    layouts["split"]=split_sketch(q,balanced(q.degree,ids,h,n))
    decisions=defaultdict(Counter)
    bands=Counter()
    for i,j,yes,_,back,_ in q.records:
        if not back:
            continue
        shared=set(q.witnesses[i]).intersection(q.witnesses[j])
        t=q._required(i,j)
        for mode,sk in layouts.items():
            lo,_,hi=bounds(i,j,q.degree,shared,sk)
            decisions[mode].update(accepted=int(lo>=t),rejected=int(hi<t))
            if mode=="fixed":
                gap=t-lo if yes else hi-t+1
                bands[int(yes),sum(gap>m for m in (16,64,256))]+=1
    return decisions,bands


@unittest.skipUnless(os.getenv("A10_BIN_DIR"),"build diagnose_v3a10 and the no_endpoint control")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A10_BIN_DIR"]).resolve()

    def check(self,graph,eps,path="A-B-A",prepared=False):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            rows=full_path_rows(*graph,path)
            truth=reference(rows,eps,5)
            expected,bands=reference_counts(graph,path,eps,truth)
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
                logs[arm]=fields(log)
                self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(rows)),cluster_part(truth))
                roles=read_roles(out/f"roles-{eps}-5.txt",len(rows))
                self.assertEqual(roles["roles"],truth["roles"])
                self.assertEqual(roles["memberships"],truth["memberships"])
                if arm=="control":
                    continue
                data,dist=suite.read_tables(out)
                result=suite.validate(logs["control"] if arm=="audit" else None,logs[arm],data,dist)
                for name,r in result.items():
                    for key in ("accepted","rejected"):
                        self.assertEqual(r[key],expected[name][key],(arm,name,key))
                for i,row in enumerate(dist):
                    self.assertEqual(int(row["requests"]),bands[i//4,i%4])
                results[arm]=result
                if arm=="zero":
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data[:-1],dist)
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data,[dict(dist[0],requests="-1"),*dist[1:]])
            return results,logs

    def test_routes(self):
        self.check(posting_graph(8,[]),"1")
        self.check(posting_graph(8,[range(8),range(8)]),"1")
        self.check(posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]]),"0.4")
        rng=random.Random(12)
        pairs=[(x,w) for x in range(128) for w in rng.sample(range(64),12)]
        results,logs=self.check(([128,64],[(0,1,pairs+pairs[:3])]),"0.9",prepared=True)
        z=results["zero"]
        self.assertGreater(z["fixed"]["prefix_reads"],0)
        self.assertGreater(z["fixed"]["stream_entries"],0)
        self.assertGreater(z["collision"]["rejected"],0)
        self.assertGreater(z["split"]["rejected"],0)
        for k in (2,5,12):
            pairs=[(x,w) for x in range(160) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9","1"):
                self.check(([160,64],[(0,1,pairs)]),eps)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                    (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                    "0.7","A-B-C-B-A")

    def test_long_gaps(self):
        # Every two groups share one posting. All degrees are n, each
        # posting has n/3 members, so the positive gap is exactly 2n/3.
        for n in (120,420):
            tables=[[i for i in range(n) if i%6 in (a,b)]
                    for a in range(6) for b in range(a+1,6)]
            data,_=self.check(posting_graph(n,tables),"1")
            self.assertGreater(data["audit"]["fixed"]["positive"],0)
            for r in data["audit"].values():
                self.assertEqual(r["accepted"]+r["rejected"],0)

    @unittest.skipUnless(os.getenv("A10_CPP_CSV"),"optional local paired run")
    def test_paired(self):
        from test_v3a5_capacity import paired
        total=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            data,logs=self.check(graph,eps,path,count%2==0)
            for arm in ("audit","zero"):
                for mode,r in data[arm].items():
                    c=total[group,eps,arm,mode]
                    c.update({k:v for k,v in r.items() if not k.endswith("_ms")})
                    c["inputs"]+=1
            count+=1
        self.assertEqual(count,460)
        keys=list(next(iter(total.values())))
        with Path(os.environ["A10_CPP_CSV"]).open("w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            w.writerow(["group","epsilon","cache","mode",*keys])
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
                return dict(fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp)), \
                 patch.dict(suite.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
                 patch.object(suite,"find_source",return_value=(case,dict(toy=source))), \
                 patch.object(suite,"build_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
            with tarfile.open(next(case.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                status=json.load(arc.extractfile(names["status.json"]))
                self.assertTrue(status["all_passed"])
                self.assertEqual((status["validated_rows"],status["gap_rows"]),(4,8))
                for f in ("trace.tsv","runs.tsv","gaps.tsv"):
                    self.assertIn(f,names)
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))


if __name__=="__main__":
    unittest.main()
