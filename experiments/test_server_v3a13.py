"""Offline A13 layout audit: CLI, full projections, archive and optional paired run."""
from collections import Counter,defaultdict
import csv
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import full_path_rows,execute,write_hin
from run_server_ablation import fields
from test_factor_class_model import posting_graph
from v3a13_certificate import half_rows
from v3a13_tiles import tiled
import run_server_v3a13 as suite


@unittest.skipUnless(os.getenv("A13_BIN_DIR"),"build the layout diagnostic first")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A13_BIN_DIR"]).resolve()

    def check(self,graph,path="A-B-A",blocks=0,prepared=False,check_python=False):
        rows=full_path_rows(*graph,path)
        factors=half_rows(graph,path)
        classes={}
        reps=[]
        for i,item in enumerate(factors):
            if not item or item not in classes:
                classes[item]=i
                reps.append(i)
        class_of={x:k for k,x in enumerate(reps)}
        pairs=common=0
        for i in reps:
            for j in rows[i]:
                if j>i and j in class_of:
                    pairs+=1
                    common+=len(rows[i]&rows[j])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            idx=root/"base.bri"
            builder="bri_build_core_index" if prepared else "bri_build_index"
            execute([suite.exe(self.bins,builder),root/"raw",idx],root/"build.log")
            data={}
            for mode in suite.MODES:
                folder=root/("layout-"+mode)
                log=root/(mode+".log")
                try:
                    execute(suite.command(self.bins,idx,path,mode,blocks,2,folder),log)
                except RuntimeError:
                    self.fail(log.read_text(errors="replace"))
                values=dict(fields(log),status=0)
                r,t,d=suite.collect(folder,values,mode,blocks,2)
                data[mode]=r
                self.assertEqual(r["classes"],len(reps))
                self.assertEqual(r["class_edges"],pairs)
                self.assertEqual(r["projected_edges"],sum(len(row)-1 for row in rows)//2)
                if not blocks:
                    self.assertEqual(r["common_sum"],common)
                if check_python and mode!="raw":
                    _,s=tiled(factors,5,owner=mode!="id",hybrid=mode=="hybrid")
                    for k in ("classes","chunks","packed_postings","tiles","payload"):
                        field={"payload":"payload_bytes","packed_postings":"packed_tables"}.get(k,k)
                        self.assertEqual(r[field],s[k],(mode,k))
                    if len(reps)>=64 and not blocks:
                        self.assertEqual(r["probes"],s["chunk_probes"])
                        self.assertEqual(r["right_builds"],s["right_builds"])
            suite.compare(data)
            changed={k:dict(v) for k,v in data.items()}
            changed["hybrid"]["common_sum"]+=1
            with self.assertRaises(ValueError):
                suite.compare(changed)
            return data

    def test_layouts(self):
        self.check(posting_graph(7,[]),check_python=True)
        self.check(posting_graph(9,[range(9),range(9)]),prepared=True,check_python=True)
        self.check(posting_graph(155,[range(80),range(30,151),range(30,151),[1,80,151,152]]),
                   check_python=True)
        rng=random.Random(1313)
        for n in (63,64,65,129):
            pairs=[(i,w) for i in range(n) for w in rng.sample(range(41),5)]
            graph=([n,41],[(0,1,pairs+pairs[:2])])
            self.check(graph,prepared=n%2==1,check_python=True)
        small=self.check(graph,blocks=2)
        self.assertEqual(small["raw"]["sampled_blocks"],2)
        self.check(([36,18,12],[(0,1,[(i,i%18) for i in range(36)]),
                  (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),3)])]),
                  path="A-B-C-B-A",check_python=True)

    def test_mixed_encoding(self):
        graph=posting_graph(130,[range(130),[0,1],[1,2]]+[[i] for i in range(130)])
        r=self.check(graph,check_python=True)["hybrid"]
        self.assertGreater(r["packed_tables"],0)
        self.assertGreater(r["raw_tables"],0)

    @unittest.skipUnless(os.getenv("A13_CPP_CSV"),"optional local paired run")
    def test_paired(self):
        from test_v3a5_capacity import paired
        totals=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            # Factor and score construction is independent of epsilon.
            if mu!=5 or eps!="0.5":
                continue
            count+=1
            data=self.check(graph,path,prepared=count%2==0)
            for mode,r in data.items():
                s=totals[group,mode]
                s.update({k:v for k,v in r.items() if not k.endswith("_ms")})
                s["inputs"]+=1
        self.assertEqual(count,230)
        with open(os.environ["A13_CPP_CSV"],"w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            keys=list(next(iter(totals.values())))
            w.writerow(["group","mode",*keys])
            for key,c in sorted(totals.items()):
                w.writerow([*key,*(c[x] for x in keys)])

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            graph=posting_graph(12,[range(5),range(5,10),[0,10],[5,10],[10,11]])
            write_hin(case/"raw",*graph)
            index=case/"base.bri"
            execute([suite.exe(self.bins,"bri_build_index"),case/"raw",index],case/"build.log")
            src=dict(index=case,index_hashes={"base.bri":suite.digest(index)},reference={"result":"toy"})
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            cfg=case/"config.json"
            cfg.write_text(json.dumps(dict(
                new_graph=dict(raw=str(case/"raw"),path="A-B-A",epsilon="0.4"),
                existing=dict(index=str(index),path="A-B-A",epsilon=0.4))))
            for custom in (False,True):
                root=case/("custom" if custom else "default")
                with patch.object(suite.platform,"system",return_value="Linux"), \
                     patch.dict(os.environ,dict(RESULT_ROOT=str(root),A13_REPEATS="2",
                                A13_BLOCKS="0",A13_CASES=str(cfg) if custom else "")), \
                     patch.dict(suite.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
                     patch.object(suite,"find_source",return_value=(case,dict(toy=src))), \
                     patch.object(suite,"build_probe",return_value=self.bins), \
                     patch.object(suite,"measured",measure):
                    self.assertEqual(suite.main(),0)
                with tarfile.open(next(root.glob("*.tar.gz"))) as arc:
                    names={Path(n).name:n for n in arc.getnames()}
                    status=json.load(arc.extractfile(names["status.json"]))
                    self.assertTrue(status["all_passed"])
                    layouts=8 if custom else 4
                    self.assertEqual((status["layouts"],status["rounds"],status["distribution_rows"]),
                                     (layouts,2*layouts,7*layouts))
                    self.assertFalse(any(p.endswith((".bri",".txt",".bin")) for p in names))
                    for name in ("summary.tsv","rounds.tsv","distribution.tsv"):
                        self.assertIn(name,names)


if __name__=="__main__":
    unittest.main()
