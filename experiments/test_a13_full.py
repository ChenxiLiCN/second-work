"""End-to-end A13: separate build/load processes vs full-path projection."""
from collections import Counter,defaultdict
import csv
import json
import os
from pathlib import Path
import random
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import run_server_a13_full as suite
import a13_catalog

from audit_semantics import (clique,cluster_part,execute,fixtures,full_path_rows,incidence,
                             read_result,read_roles,reference,write_hin)
from run_server_ablation import fields
from run_server_v3a12 import exe
from test_factor_class_model import posting_graph
from v3a13_certificate import Certificate,half_rows
from v3a13_schema import SchemaIndex


@unittest.skipUnless(os.getenv("A13_FULL_BIN"),"requires A13 binaries")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A13_FULL_BIN"]).resolve()
        self.a13=exe(self.bins,"a13")

    def check(self,graph,path,epsilons,maximum=5,layouts=("owner",),prepared=False):
        rows=full_path_rows(*graph,path)
        expected=Certificate.build(half_rows(graph,path),maximum,width=32)[0].pack()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            builder="bri_build_core_index" if prepared else "bri_build_index"
            bri=root/"base.bri"
            execute([exe(self.bins,builder),root/"raw",bri],root/"build.log")
            log=root/"run.log"
            first=None
            for mode in layouts:
                cert=root/(mode+".a13")
                execute([self.a13,"build",bri,path,maximum,mode,cert],log)
                m=fields(log)
                self.assertEqual(int(m["index_bytes"]),cert.stat().st_size)
                binary=cert.read_bytes()
                if first is None:
                    first=binary
                self.assertEqual(binary,first)
                _,cap,length,n,g,k,_=struct.unpack_from("<7Q",binary)
                self.assertEqual((cap,n,g,k),(maximum,len(rows),len(expected.members),len(expected.edges)))
                start=56+length+4*(n+g)
                actual=set(struct.iter_unpack("<III",binary[start:start+12*k]))
                target=set()
                for _,u,v in expected.edges:
                    x,y=expected.members[u][0],expected.members[v][0]
                    target.add((u,v,len(rows[x]&rows[y])))
                self.assertEqual(actual,target)
                for eps in epsilons:
                    for mu in range(2,maximum+1):
                        execute([self.a13,"query",cert,path,eps,mu,root],log)
                        truth=reference(rows,eps,mu)
                        actual=read_result(root/f"result-{eps}-{mu}.txt",n)
                        roles=read_roles(root/f"roles-{eps}-{mu}.txt",n)
                        self.assertEqual(actual,cluster_part(truth),(path,eps,mu))
                        self.assertEqual(roles["roles"],truth["roles"])
                        self.assertEqual(roles["memberships"],truth["memberships"])
            return m

    def test_cases(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f.get("path","A-B-A"),[f["epsilon"]],max(f["mu"],5))
        self.check(posting_graph(7,[]),"A-B-A",["1"])
        self.check(incidence(4,[(0,1),(1,2),(2,3),(3,0)]),
                   "A-B-A",["0.6666666666666666","0.6666666666666667"])
        self.check(incidence(11,clique(range(5))+clique(range(5,10))+[(0,5),(0,10),(5,10)]),
                   "A-B-A",["0.42","0.43"],layouts=("raw","owner","hybrid"))
        self.check(posting_graph(155,[range(80),range(30,151),range(30,151),[1,80,151,152]]),
                   "A-B-A",["0.45","1"],maximum=8,prepared=True)
        rng=random.Random(13)
        pairs=[(x,w) for x in range(133) for w in rng.sample(range(48),7)]
        m=self.check(([133,48],[(0,1,pairs+pairs[:2])]),"A-B-A",["0.5","0.9"],
                     layouts=("owner","raw","hybrid"))
        self.assertGreater(int(m["batches"]),1)
        self.check(([24,12,9],[(0,1,[(i,i%12) for i in range(24)]),
                   (1,2,[(i,w) for i in range(12) for w in rng.sample(range(9),3)])]),
                   "A-B-C-B-A",["0.5","0.9"])

    def test_storage_and_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            graph=([6,8,3],[(0,1,[(i%6,i) for i in range(8)]+[(0,0),(0,1)]),
                              (1,2,[(i,i%3) for i in range(8)])])
            write_hin(root/"raw",*graph)
            bri=root/"base.bri"
            log=root/"run.log"
            cert=root/"view.a13"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],log)
            execute([self.a13,"plan",bri],log)
            self.assertEqual({r.split()[0] for r in log.read_text().splitlines()},set(SchemaIndex.build(graph,5).tables))
            path="A-B-C-B-A"
            cmd=[self.a13,"build",bri,path,5,"owner",cert]
            execute(cmd+[1],log,reject_message="pair limit")
            self.assertFalse(cert.exists())
            execute(cmd,log)
            execute(cmd,log,reject_message="choose a new certificate")
            original=cert.read_bytes()
            for name,p,m in ((cert,"A-B-A",5),(cert,path,6),(root/"absent",path,3)):
                q=[self.a13,"query",name,p,"0.5",m,root]
                execute(q,log,reject_message="fall back")
                execute(q+[bri],log)
                self.assertEqual(fields(log)["algorithm"],"a5_fallback")
                truth=reference(full_path_rows(*graph,p),"0.5",m)
                self.assertEqual(read_result(root/f"result-0.5-{m}.txt",6),cluster_part(truth))
                self.assertEqual(read_roles(root/f"roles-0.5-{m}.txt",6)["roles"],truth["roles"])
            q=[self.a13,"query",cert,path,"0.5",5,root,bri]
            cert.write_bytes(original[:-1])
            execute(q,log,reject_message="size")
            cert.write_bytes(original[:-1]+bytes([original[-1]^1]))
            execute(q,log,reject_message="checksum")
            catalog=root/"catalog"
            index=a13_catalog.build(self.a13,bri,catalog,5,0)
            self.assertIn(path,index["views"])
            for p,m,route in [(path,5,"a13_query"),(path,6,"a5_fallback"),("A-B-A-B-A",4,"a5_fallback")]:
                report=a13_catalog.query(self.a13,catalog,p,"0.5",m,root)
                self.assertIn("algorithm="+route,report)
                truth=reference(full_path_rows(*graph,p),"0.5",m)
                self.assertEqual(read_result(root/f"result-0.5-{m}.txt",6),cluster_part(truth))
            limited=root/"limited"
            low=a13_catalog.build(self.a13,bri,limited,5,1)
            self.assertEqual(low["views"][path]["status"],"over_budget")
            self.assertIn("algorithm=a5_fallback",a13_catalog.query(self.a13,limited,path,"0.5",5,root))

    def test_benchmark(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            graph=incidence(11,clique(range(5))+clique(range(5,10))+[(0,5),(0,10),(5,10)])
            write_hin(root/"raw",*graph)
            config=root/"cases.json"
            config.write_text(json.dumps({"toy":dict(raw=str(root/"raw"),path="A-B-A",epsilon="0.5")}))
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,elapsed_s=0.123,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A13_ROUNDS="2",A13_CASES=str(config),
                                            A13_HINSCAN="0",A13_PAIR_LIMIT="0",A13_DATASET="")), \
                 patch.object(suite,"compile_tools",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
                run=next(p for p in root.glob("*-a13-full-*") if p.is_dir())
                case=run/"toy"
                if exe(self.bins,"pscan_baseline").is_file():
                    result=next(csv.DictReader((run/"queries.tsv").read_text().splitlines(),delimiter="\t"))
                    suite.benchmark_hinscan(case,self.bins,case/"base.bri","A-B-A","0.5",
                                            {"result":result["result_sha256"]},30)
            with tarfile.open(next(root.glob("*.tar.gz"))) as arc:
                report=json.load(arc.extractfile(run.name+"/status.json"))
                self.assertEqual((report["queries"],report["comparisons"]),(18,8))
                self.assertFalse(any(n.endswith((".bri",".txt",".a13")) for n in arc.getnames()))
            # Exercise the historical default route and result hashes independently.
            rows=list(csv.DictReader((run/"queries.tsv").read_text().splitlines(),delimiter="\t"))
            ref=dict(result=rows[0]["result_sha256"],roles=rows[0]["roles_sha256"])
            base=root/"history"/"index"
            base.mkdir(parents=True)
            (base/"base.bri").write_bytes((run/"toy"/"base.bri").read_bytes())
            old=base.parent/"A-B-A"
            old.mkdir()
            (old/"baseline.json").write_text(json.dumps(dict(result_sha256=ref["result"],compute_s=1)))
            src=dict(index=base,reference=ref,index_hashes={"base.bri":suite.digest(base/"base.bri")})
            names=("yelp","imdb_large","foursquare")
            dest=root/"historical"
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=str(dest),A13_ROUNDS="1",A13_CASES="",
                                            A13_HINSCAN="0",A13_PAIR_LIMIT="0",A13_DATASET="imdb_large")), \
                 patch.dict(suite.CASES,{n:("A-B-A","0.5") for n in names},clear=True), \
                 patch.object(suite,"find_source",return_value=(base.parent,{n:src for n in names})), \
                 patch.object(suite,"compile_tools",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
            self.assertIn("historical_hinscan_ms",next(dest.glob("*/summary.tsv")).read_text())

    @unittest.skipUnless(os.getenv("A13_FULL_CSV"),"optional full paired verification")
    def test_paired(self):
        from test_v3a5_capacity import paired
        totals=defaultdict(Counter)
        count=0
        keys="vertices classes projected_edges class_pairs protected_edges residual forest stored_edges index_bytes".split()
        for group,graph,eps,mu,path in paired():
            if eps!="0.5" or mu!=5:
                continue
            count+=1
            m=self.check(graph,path,["0.5","0.9"],prepared=count%2==0)
            totals[group].update({k:int(m[k]) for k in keys})
            totals[group].update(inputs=1,queries=8)
        self.assertEqual(count,230)
        with open(os.environ["A13_FULL_CSV"],"w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            fields_out=["inputs","queries",*keys]
            w.writerow(["group",*fields_out])
            for group,c in sorted(totals.items()):
                w.writerow([group,*(c[k] for k in fields_out)])


if __name__=="__main__":
    unittest.main()
