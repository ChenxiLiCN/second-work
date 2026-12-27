"""Local A7 opportunity probe versus independent HIN projection and A5."""
import csv
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import (cluster_part, execute, full_path_rows, read_result, read_roles,
                             reference, write_hin)
from run_server_ablation import fields
from test_factor_class_model import posting_graph


def centers(duplicate=False):
    tables = [list(range(8))]
    if duplicate:
        tables.append([0,4])
    for u in range(8):
        leaves = list(range(8+12*u,20+12*u))
        tables.append(leaves)
        tables.extend([u,x] for x in leaves)
    return posting_graph(104,tables)


@unittest.skipUnless(os.getenv("A7_BIN_DIR"),"compile A7 diagnostic and A5 first")
class Probe(unittest.TestCase):
    def run_graph(self,graph,eps,path="A-B-A",prepared=False):
        from run_server_v3a7 import validate
        binaries = Path(os.environ["A7_BIN_DIR"])
        ext = ".exe" if os.name=="nt" else ""
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            write_hin(case/"raw",*graph)
            builder = "bri_build_core_index" if prepared else "bri_build_index"
            bri = case/"base.bri"
            execute([binaries/(builder+ext),case/"raw",bri],case/"build.log")
            truth = reference(full_path_rows(*graph,path),eps,5)
            for label,binary in (("base","bri_query_ordered_v3a5_1024"),("probe","diagnose_v3a7"),
                                 ("cut","bri_query_ordered_v3a7cut")):
                out = case/label
                log=case/(label+".log")
                try:
                    execute([binaries/(binary+ext),bri,path,eps,5,out],log)
                except RuntimeError:
                    self.fail((label,path,eps,log.read_text(encoding="utf-8")))
                self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(truth["cores"])),
                                 cluster_part(truth))
                roles = read_roles(out/f"roles-{eps}-5.txt",len(truth["cores"]))
                self.assertEqual(roles["roles"],truth["roles"])
                self.assertEqual(roles["memberships"],truth["memberships"])
            base,probe = fields(case/"base.log"),fields(case/"probe.log")
            for key in ("qualify_candidates","incoming_decisions","qualify_checks",
                        "qualify_predicates","mask_qualify_rejects","mask_tests",
                        "witness_entries_read","adaptive_full_checks"):
                self.assertEqual(base[key],probe[key],key)
            with (case/"probe"/"a7.tsv").open(encoding="utf8") as f:
                rows = list(csv.DictReader(f,delimiter="\t"))
            validate(probe,rows)
            from run_server_v3a7 import check_pair
            cut = fields(case/"cut.log")
            check_pair(base,cut,probe,rows[0])
            with self.assertRaises(ValueError):
                check_pair(base,dict(cut,activation_calls="-1"),probe,rows[0])
            for r in rows:
                for key in ("qualify_candidates","incoming_decisions","qualify_checks","mask_qualify_rejects"):
                    r[key]=probe[key]
                for key in ("early_probes","early_skips"):
                    r[key]=cut[key]
                r["cut_qualify_candidates"]=cut["qualify_candidates"]
                r["cut_removed_entries"]=int(base["candidate_posting_entries_read"])-int(cut["candidate_posting_entries_read"])
            return {(int(r["k"]),r["rule"]):r for r in rows}

    def test_hand(self):
        result = self.run_graph(centers(),"0.9")
        self.assertEqual(int(result[4,"cut"]["gone_incoming"]),16)
        self.assertEqual(int(result[4,"cut"]["incoming_copies"]),28)
        self.assertEqual(int(result[4,"cut"]["live_copies"]),56)
        for rule in ("ideal","safe","or","lane"):
            r = result[4,rule]
            self.assertEqual(int(r["saved_tests"]),16)
            self.assertEqual(int(r["gone_incoming"]),16)
            self.assertEqual(int(r["gone_owned"]),16)
            self.assertEqual(int(r["skipped_blocks"]),8)
            self.assertEqual(int(result[8,rule]["saved_tests"]),0)
        r = self.run_graph(centers(True),"0.9",prepared=True)[4,"or"]
        self.assertGreater(int(r["partial_candidates"]),0)
        self.assertEqual(int(r["saved_tests"]),15)

    def test_archive(self):
        import run_server_v3a7 as runner
        binaries=Path(os.environ["A7_BIN_DIR"])
        ext=".exe" if os.name=="nt" else ""
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp)
            bri=case/"base.bri"
            write_hin(case/"raw",*centers(True))
            execute([binaries/("bri_build_index"+ext),case/"raw",bri],case/"build.log")
            execute([binaries/("bri_query_ordered_v3a5_1024"+ext),bri,"A-B-A","0.9",5,case/"base"],
                    case/"base.log")
            source=dict(index=case,index_hashes={"base.bri":runner.digest(bri)},
                        reference=runner.hashes(case/"base","0.9"))
            def measure(prefix,cmd,limit):
                log=prefix.with_suffix(".log")
                execute(cmd,log)
                return dict(fields(log),status=0,max_rss_kb="1")
            with patch.object(runner.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp)), \
                 patch.dict(runner.CASES,dict(toy=("A-B-A","0.9")),clear=True), \
                 patch.object(runner,"find_source",return_value=(case,dict(toy=source))), \
                 patch.object(runner,"build_probe",return_value=binaries/("diagnose_v3a7"+ext)), \
                 patch.object(runner,"measured",measure):
                self.assertEqual(runner.main(),0)
            with tarfile.open(next(case.glob("*.tar.gz"))) as arc:
                names={Path(n).name:n for n in arc.getnames()}
                self.assertEqual(json.load(arc.extractfile(names["status.json"]))["validated_rows"],15)
                self.assertIn("strata.tsv",names)
                self.assertIn("summary.tsv",names)
                self.assertIn("timing.tsv",names)
                self.assertFalse(any(n.endswith((".bri",".txt")) for n in names))

    def test_random(self):
        rng = random.Random(20261226)
        for k in (2,5,12):
            n = 128
            pairs = [(x,w) for x in range(n) for w in rng.sample(range(64),k)]
            for eps in ("0.5","0.9"):
                self.run_graph(([n,64],[(0,1,pairs+pairs[:4])]),eps,prepared=k==5)
        graph = ([36,18,10],[(0,1,[(x,x%18) for x in range(36)]),
                              (1,2,[(x,w) for x in range(18) for w in rng.sample(range(10),3)])])
        self.run_graph(graph,"0.8","A-B-C-B-A")
        self.run_graph(posting_graph(8,[]),"1")

    @unittest.skipUnless(os.getenv("A7_LOCAL_CSV"),"optional A5 paired regression")
    def test_paired(self):
        from test_v3a5_capacity import paired
        from collections import Counter,defaultdict
        totals=defaultdict(Counter)
        runs=0
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            result=self.run_graph(graph,eps,path,prepared=runs%2==0)
            for (k,rule),r in result.items():
                totals[group,eps,k,rule].update({key:int(v) for key,v in r.items()
                                                if key not in ("rule","k")})
                totals[group,eps,k,rule]["inputs"]+=1
            runs+=1
        self.assertEqual(runs,460)
        fields=list(next(iter(totals.values())))
        with Path(os.environ["A7_LOCAL_CSV"]).open("w",newline="",encoding="utf-8") as stream:
            out=csv.writer(stream)
            out.writerow(["group","epsilon","k","rule",*fields])
            for key,s in sorted(totals.items()):
                out.writerow([*key,*(s[x] for x in fields)])


if __name__=="__main__":
    unittest.main()
