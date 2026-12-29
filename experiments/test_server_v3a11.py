"""Local CLI and replay controls. Optional 460-case audit uses both cache modes."""
from collections import Counter,defaultdict
from run_server_ablation import fields
from block_candidate_model import RawBlockIndex
from test_v3a6_cpp import bucket
from v3a11_deferred import Deferred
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
import run_server_v3a11 as suite



def reference_counts(graph,path,eps,truth):
    index=RawBlockIndex(*graph)
    expected={}
    for mode in ("noncore","all","pending"):
        q=Deferred(index,path,eps,5,variant=mode,hashes=[bucket(i) for i in range(len(truth["roles"]))])
        if q.run()!=truth:
            raise AssertionError("projection mismatch in Python model")
        if not q.core:
            q.stats["late_nn"]=sum(map(len,q.deferred))
        expected[mode]=q.stats
    expected["lazy"]=expected["all"]
    return expected


@unittest.skipUnless(os.getenv("A11_BIN_DIR"),"build diagnose_v3a11 and the no_endpoint control")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A11_BIN_DIR"]).resolve()

    def check(self,graph,eps,path="A-B-A",prepared=False):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            rows=full_path_rows(*graph,path)
            truth=reference(rows,eps,5)
            expected=reference_counts(graph,path,eps,truth)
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
                for name,s in expected.items():
                    for key in ("queued","released","discard_nn","retained","transferred",
                                "late_nn","same_label","late_check","late_yes"):
                        self.assertEqual(result[name][key],s[key],(arm,name,key))
                    self.assertEqual(result[name]["requests"],s["predicate_qualify"])
                results[arm]=result
                if arm=="zero":
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data[:-1],dist)
                    with self.assertRaises(ValueError):
                        suite.validate(None,logs[arm],data,[dict(dist[0],pairs="-1"),*dist[1:]])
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
        self.assertGreater(z["all"]["queued"],0)
        self.assertGreater(z["all"]["released"],0)
        for k in (2,5,12):
            pairs=[(x,w) for x in range(160) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9","1"):
                self.check(([160,64],[(0,1,pairs)]),eps)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                    (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                    "0.7","A-B-C-B-A")

    def test_transfers(self):
        rng=random.Random(1102)
        total=Counter()
        for trial in range(40):
            n=rng.randrange(8,32)
            tables=[rng.sample(range(n),rng.randrange(2,min(n,9))) for _ in range(n)]
            out,_=self.check(posting_graph(n,tables),("0.6","0.8","0.9","1")[trial%4])
            total.update(out["audit"]["all"])
        for key in ("transferred","discard_nn","late_check","late_yes","same_label"):
            self.assertGreater(total[key],0,key)

    @unittest.skipUnless(os.getenv("A11_CPP_CSV"),"optional local paired run")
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
                    c.update({k:v for k,v in r.items() if k!="peak_slots"})
                    c["peak_slots"]=max(c["peak_slots"],r["peak_slots"])
                    c["inputs"]+=1
            count+=1
        self.assertEqual(count,460)
        keys=list(next(iter(total.values())))
        with Path(os.environ["A11_CPP_CSV"]).open("w",encoding="utf8",newline="") as f:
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
                self.assertEqual((status["validated_rows"],status["flow_rows"]),(5,75))
                for f in ("trace.tsv","runs.tsv","flow.tsv"):
                    self.assertIn(f,names)
                self.assertFalse(any(p.endswith((".bri",".txt")) for p in names))


if __name__=="__main__":
    unittest.main()
