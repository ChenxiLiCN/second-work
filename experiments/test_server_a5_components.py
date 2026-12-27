"""A5 component CLI, independent projection, and archive checks."""
import csv
import io
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import (cluster_part, execute, full_path_rows, read_result,
                             read_roles, reference, write_hin)
import run_server_a5_components as runner


@unittest.skipUnless(os.environ.get("A5_COMPONENT_BIN"),"compile A5 component binaries")
class Components(unittest.TestCase):
    def setUp(self):
        self.binaries = Path(os.environ["A5_COMPONENT_BIN"]).resolve()
        self.ext = ".exe" if os.name=="nt" else ""
        self.program = self.binaries/("bri_query_ordered_a5_components"+self.ext)

    def make_case(self,case,graph,path,eps,prepared):
        write_hin(case/"raw",*graph)
        build = "bri_build_core_index" if prepared else "bri_build_index"
        bri = case/"base.bri"
        execute([self.binaries/(build+self.ext),case/"raw",bri],case/"build.log")
        execute([self.binaries/("bri_query_ordered_v3a5_1024"+self.ext),bri,path,eps,5,case/"base"],
                case/"base.log")
        return dict(index=case,index_hashes={"base.bri":runner.digest(bri)},
                    reference=runner.hashes(case/"base",eps))

    def test_all_arms(self):
        rng = random.Random(20261227)
        endpoint = [[0,1,2,3],[0,1,4],[0,5,6,7,8],[1,9,10,11,12],[1,9]]
        endpoint += [[x,*range(13,21)] for x in range(5,13)]
        graphs = [(([21,len(endpoint)],[(0,1,[(u,w) for w,p in enumerate(endpoint) for u in p])]),
                   "A-B-A","0.5")]
        for k in (3,6,12):
            pairs = [(x,w) for x in range(128) for w in rng.sample(range(64),k)]
            graphs.append((([128,64],[(0,1,pairs+pairs[:2])]),"A-B-A","0.9" if k==3 else "0.5"))
        graphs.append((([40,18,12],[(0,1,[(i,i%18) for i in range(40)]),
                       (1,2,[(i,w) for i in range(18) for w in rng.sample(range(12),2)])]),
                       "A-B-C-B-A","0.9"))
        for number,(graph,path,eps) in enumerate(graphs):
            with tempfile.TemporaryDirectory() as tmp:
                case = Path(tmp)
                source = self.make_case(case,graph,path,eps,number%2==0)
                truth = reference(full_path_rows(*graph,path),eps,5)
                records = {}
                for arm in runner.ARMS:
                    out,log = case/arm,case/(arm+".log")
                    execute([self.program,case/"base.bri",path,eps,5,out,arm],log)
                    self.assertEqual(runner.hashes(out,eps),source["reference"])
                    self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(truth["cores"])),
                                     cluster_part(truth))
                    roles=read_roles(out/f"roles-{eps}-5.txt",len(truth["cores"]))
                    self.assertEqual(roles["roles"],truth["roles"])
                    self.assertEqual(roles["memberships"],truth["memberships"])
                    records[arm]=runner.metrics(arm,dict(runner.fields(log),status=0,max_rss_kb="1"))
                runner.validate_set(records)
                old = runner.fields(case/"base.log")
                for key in runner.INVARIANTS:
                    self.assertEqual(records["full"][key],int(old[key]))
                if number==0:
                    self.assertEqual(records["full"]["endpoint_accepts"],1)
                    self.assertEqual(records["no_endpoint"]["exact_similarity_checks"],
                                     records["full"]["exact_similarity_checks"]+1)
                    for arm,key in (("lean","endpoint_accepts"),("no_seed","block_core_vertices"),
                                    ("no_mask","mask_tests"),("no_reuse","positive_bytes"),
                                    ("no_budget","budget_updates"),("no_owner","disjoint_rejects")):
                        bad = {a:dict(row) for a,row in records.items()}
                        bad[arm][key]+=1
                        with self.assertRaises(ValueError,msg=(arm,key)):
                            runner.validate_set(bad)
                    execute([self.program,case/"base.bri",path,eps,5,case/"bad","unknown"],
                            case/"bad.log",reject_message="unknown A5")
                    execute([self.program,case/"base.bri",path,eps,7,case/"bad","full"],
                            case/"bad.log",reject_message="mu=5")

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            graph=([12,5],[(0,1,[(u,w) for w,p in enumerate(
                   [range(5),range(5,10),[0,10],[5,10],[10,11]]) for u in p])])
            source=self.make_case(case,graph,"A-B-A","0.4",True)
            def measure(prefix,cmd,limit):
                log=prefix.with_suffix(".log")
                execute(cmd,log)
                return dict(runner.fields(log),status=0,max_rss_kb="1")
            with patch.object(runner.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp)), \
                 patch.dict(runner.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
                 patch.object(runner,"find_source",return_value=(case,dict(toy=source))), \
                 patch.object(runner,"compile_suite",return_value=self.program), \
                 patch.object(runner,"measured",measure):
                self.assertEqual(runner.main(),0)
            with tarfile.open(next(case.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                self.assertEqual(json.load(arc.extractfile(names["status.json"]))["validated_runs"],32)
                with io.TextIOWrapper(arc.extractfile(names["runs.tsv"])) as f:
                    rows=list(csv.DictReader(f,delimiter="\t"))
                self.assertEqual([r["variant"] for r in rows],list(runner.ARMS)+list(reversed(runner.ARMS)))
                self.assertIn("summary.tsv",names)
                self.assertFalse(any(n.endswith((".txt",".bri")) for n in names))


if __name__=="__main__":
    unittest.main()
