"""Local CLI and replay controls. Optional 460-case audit uses both cache modes."""
from collections import Counter,defaultdict
from run_server_ablation import fields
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
from test_v3a6_cpp import bucket
import run_server_v3a12 as suite

def paired_graph(interleave):
    # Keep every component's relative vertex order, degrees and row format.
    pairs=[]
    start=0
    while len(pairs)<640:
        seen={}
        for i in range(start,start+128):
            h=bucket(i)
            if h in seen:
                pairs.append((seen[h],i))
                break
            seen[h]=i
        start+=128
    blocks=[pairs[k:k+8] for k in range(0,len(pairs),8)]
    if interleave:
        blocks=[list(col) for j in range(0,len(blocks),8) for col in zip(*blocks[j:j+8])]
    tables=[]
    for block in blocks:
        for i,a in enumerate(block):
            for b in block[i+1:]:
                tables.extend([[x,y] for x in a for y in b])
    return posting_graph(start,tables)



@unittest.skipUnless(os.getenv("A12_BIN_DIR"),"build diagnose_v3a12 and the no_endpoint control")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A12_BIN_DIR"]).resolve()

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
            for arm in ("control","audit","tiny"):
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
                results[arm]=result
                if arm=="tiny":
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data[:-1],dist)
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data,[dict(dist[0],calls="-1"),*dist[1:]])
            return results,logs

    def test_routes(self):
        self.check(posting_graph(8,[]),"1")
        self.check(posting_graph(8,[range(8),range(8)]),"1")
        self.check(posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]]),"0.4")
        rng=random.Random(12)
        pairs=[(x,w) for x in range(128) for w in rng.sample(range(64),12)]
        results,logs=self.check(([128,64],[(0,1,pairs+pairs[:3])]),"0.9",prepared=True)
        self.assertGreater(results["audit"]["fixed","force"]["prefix_calls"],0)
        self.assertGreater(results["audit"]["fixed","credit"]["extra"],0)
        for k in (2,5,12):
            pairs=[(x,w) for x in range(160) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9","1"):
                self.check(([160,64],[(0,1,pairs)]),eps)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                    (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                    "0.7","A-B-C-B-A")

    def test_pressure(self):
        rng=random.Random(27)
        pairs=[(128*g+x,g*64+w) for g in range(8) for x in range(128) for w in rng.sample(range(64),12)]
        data,_=self.check(([1024,512],[(0,1,pairs)]),"0.9")
        old=data["tiny"]["fixed","original"]
        self.assertGreater(old["evictions"],1024)
        self.assertGreater(old["first_pressure"],0)
        self.assertGreater(old["streams"],0)
        self.assertEqual(data["audit"]["fixed","original"]["first_pressure"],0)

    def test_locality(self):
        rows=[]
        for order in (False,True):
            data,_=self.check(paired_graph(order),"1")
            baseline=data["tiny"]["fixed","original"]
            self.assertGreater(baseline["evictions"],1024)
            rows.append(baseline)
            print("interleaved" if order else "packed",baseline)
        self.assertEqual(rows[0]["calls"],rows[1]["calls"])
        self.assertEqual(rows[0]["first_pressure"],0)
        self.assertGreater(rows[0]["longest_blocked"],0)
        self.assertGreater(rows[1]["first_pressure"],0)

    @unittest.skipUnless(os.getenv("A12_CPP_CSV"),"optional local paired run")
    def test_paired(self):
        from test_v3a5_capacity import paired
        total=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            data,logs=self.check(graph,eps,path,count%2==0)
            for arm in ("audit","tiny"):
                for (schedule,policy),r in data[arm].items():
                    c=total[group,eps,arm,schedule,policy]
                    c.update({k:v for k,v in r.items() if k not in ("first_pressure","peak_cache_bytes","longest_blocked")})
                    c["triggered"]+=int(r["first_pressure"]!=0)
                    c["inputs"]+=1
            count+=1
        self.assertEqual(count,460)
        keys=list(next(iter(total.values())))
        with Path(os.environ["A12_CPP_CSV"]).open("w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            w.writerow(["group","epsilon","cache","schedule","policy",*keys])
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
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A12_CASES="")), \
                 patch.dict(suite.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
                 patch.object(suite,"find_source",return_value=(case,dict(toy=source))), \
                 patch.object(suite,"build_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
            with tarfile.open(next(case.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                status=json.load(arc.extractfile(names["status.json"]))
                self.assertTrue(status["all_passed"])
                self.assertEqual((status["validated_rows"],status["gate_rows"]),(10,80))
                for f in ("trace.tsv","runs.tsv","gates.tsv"):
                    self.assertIn(f,names)
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))
            cfg=case/"config.json"
            cfg.write_text(json.dumps(dict(
                new_graph=dict(raw=str(case/"raw"),path="A-B-A",epsilon="0.4"),
                existing=dict(index=str(index),path="A-B-A",epsilon=0.4))))
            custom=case/"custom"
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=str(custom),A12_CASES=str(cfg))), \
                 patch.object(suite,"build_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
            with tarfile.open(next(custom.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                info=json.load(arc.extractfile(names["status.json"]))
                self.assertEqual((info["validated_rows"],info["gate_rows"]),(20,160))
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))
            cfg.write_text(json.dumps({"../escape":{}}))
            with self.assertRaises(ValueError):
                suite.load_cases(cfg)


if __name__=="__main__":
    unittest.main()
