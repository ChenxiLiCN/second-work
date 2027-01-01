"""Independent projection checks of the opt-in C++ A14 commands."""
import csv
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import run_server_a14_range as suite
from audit_semantics import (clique,cluster_part,execute,full_path_rows,incidence,
                             read_result,read_roles,reference,write_hin)
from run_server_ablation import fields
from run_server_v3a12 import exe
from test_v3a5_capacity import paired


@unittest.skipUnless(os.getenv("A14_BIN_DIR"),"requires A14 binaries")
class Tests(unittest.TestCase):
    def check(self,graph,path,epsilons,limits=False):
        bins=Path(os.environ["A14_BIN_DIR"]).resolve()
        app=exe(bins,"a13")
        rows=full_path_rows(*graph,path)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            log=root/"run.log"
            bri=root/"base.bri"
            execute([exe(bins,"bri_build_index"),root/"raw",bri],log)
            big,small,fresh=[root/name for name in ("big","small","fresh")]
            for m,target in ((5,big),(4,fresh)):
                execute([app,"build",bri,path,m,"owner",target,0,"grouped",64],log)
            original=big.read_bytes()
            execute([app,"shrink",big,4,small],log)
            self.assertEqual(small.read_bytes(),fresh.read_bytes())
            self.assertLessEqual(small.stat().st_size,big.stat().st_size)
            for eps in epsilons:
                for cert,mu in ((small,5),(big,6)):
                    execute([app,"query-plus",cert,path,eps,mu,root],log)
                    self.assertEqual(fields(log)["algorithm"],"a14_query")
                    truth=reference(rows,eps,mu)
                    self.assertEqual(read_result(root/f"result-{eps}-{mu}.txt",len(rows)),cluster_part(truth))
                    roles=read_roles(root/f"roles-{eps}-{mu}.txt",len(rows))
                    for k in ("memberships","roles"):
                        self.assertEqual(roles[k],truth[k])
            if limits:
                for args in ([big,5,root/"copy"],[small,5,root/"copy"]):
                    execute([app,"shrink",*args],log,reject_message="smaller")
                execute([app,"shrink",big,4,big],log,reject_message="new certificate")
                for cert,mu in ((big,7),(small,6)):
                    cmd=[app,"query-plus",cert,path,"1",mu,root]
                    execute(cmd,log,reject_message="fall back")
                    execute(cmd+[bri],log)
                    self.assertEqual(fields(log)["algorithm"],"a5_fallback")
                    self.assertEqual(read_result(root/f"result-1-{mu}.txt",len(rows)),
                                     cluster_part(reference(rows,"1",mu)))
                execute([app,"query",big,path,"1",6,root],log,reject_message="fall back")
                execute([app,"query-plus",big,"wrong","1",6,root],log,reject_message="fall back")
                broken=root/"broken"
                broken.write_bytes(original[:-1]+bytes([original[-1]^1]))
                execute([app,"shrink",broken,4,root/"copy"],log,reject_message="checksum")
                self.assertFalse((root/"copy").exists())
            self.assertEqual(original,big.read_bytes())

    def test_boundaries(self):
        for n in (6,7):
            self.check(incidence(n,clique(range(n))),"A-B-A",["1"],limits=n==7)
        self.check(([9,4],[(0,1,[(i,w) for i in range(9) for w in (i%4,(i+1)%4)])]),
                   "A-B-A",["0.5","0.9","1"])
        self.check(incidence(7,[]),"A-B-A",["1"])

    def test_runner(self):
        bins=Path(os.environ["A14_BIN_DIR"]).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*incidence(9,clique(range(7))+[(6,7),(7,8)]))
            bri=root/"base.bri"
            execute([exe(bins,"bri_build_index"),root/"raw",bri],root/"prepare.log")
            cfg=root/"cases.json"
            suite.save_json(cfg,dict(toy=dict(index=str(bri),path="A-B-A",epsilon="0.5")))
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,elapsed_s=0.01,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A13_CASES=str(cfg),A13_DATASET="")), \
                 patch.object(suite,"compile_range",return_value=bins), \
                 patch.object(suite.full,"measured",measure):
                self.assertEqual(suite.main(),0)
                run=next(p for p in root.glob("*-a14-range-*") if p.is_dir())
                with tarfile.open(str(run)+".tar.gz") as arc:
                    def table(name):
                        data=arc.extractfile(run.name+"/"+name+".tsv").read().decode()
                        return list(csv.DictReader(data.splitlines(),delimiter="\t"))
                    info=json.load(arc.extractfile(run.name+"/status.json"))
                    self.assertTrue(info["all_passed"])
                    self.assertEqual((len(table("builds")),len(table("queries")),len(table("summary"))),(3,20,4))
                    self.assertFalse(any(n.endswith((".bri",".txt",".a13")) for n in arc.getnames()))
                    for mu,arms in (("5",{"a5","m5","replay"}),("6",{"a5","m5_plus"})):
                        group=[x for x in table("queries") if x["mu"]==mu and x["epsilon"]=="0.5"]
                        self.assertEqual({r["arm"] for r in group},arms)
                        self.assertEqual(len({(r["result_sha256"],r["roles_sha256"]) for r in group}),1)
                with patch.object(suite.full,"hashes",return_value=dict(result="bad",roles="bad")):
                    # A common error in all outputs must still be caught against history.
                    target=root/"historical"
                    target.mkdir()
                    src=dict(index=root,index_hashes={"base.bri":suite.digest(bri)},
                             reference=dict(result="expected",roles="expected"))
                    with self.assertRaisesRegex(ValueError,"role mismatch"):
                        suite.experiment(root,target,bins,src,"A-B-A","0.5",30,1)
                with patch.object(suite,"prior_digest",return_value="invalid"):
                    self.assertEqual(suite.main(),1)

    @unittest.skipUnless(os.getenv("A14_CPP_ALL"),"optional local paired suite")
    def test_paired(self):
        count=0
        for group,graph,eps,mu,path in paired():
            if (eps,mu)==("0.5",5):
                with self.subTest(group=group,case=count):
                    self.check(graph,path,["0.5","0.9"])
                count+=1
        self.assertEqual(count,230)
