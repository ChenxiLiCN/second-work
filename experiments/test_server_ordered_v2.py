"""Synthetic CLI differential tests and experiment protocol checks."""
import csv
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import (cluster_part, execute, fixtures, full_path_rows, incidence,
                             read_result, read_roles, reference, write_hin)
import run_server_ordered_v2 as runner


class OrderedRunnerTests(unittest.TestCase):
    def test_reject_bad_modes_and_inconsistent_counters(self):
        m = {key: "0" for key in runner.COMMON + runner.ORDERED + runner.MERGE}
        m.update(status=0, block_mode="9", semantics_version="hinscan_nonindependent_v1",
                 mu_counts_self="1", mu="5", pscan_other_mu="4", witness_prefix="1",
                 witness_reuse="0", reverse_witness="0", cache_budget_mib="32",
                 target_vertices="8", algorithm="ordered_v2", positive_capacity="4",
                 positive_bytes="128", boundary_bytes="64", online_compute_ms="0.1",
                 max_rss_kb="1000", elapsed_s=0.002)
        runner.validate("v2", m)
        for key, value in (("spilled_rows","1"), ("rechecks","1"), ("witness_reuse","1"),
                           ("certificate_bytes","512"), ("mu","4"), ("block_mode","11"),
                           ("algorithm","old"), ("query_call_ms","nan"), ("status",1),
                           ("cut_skipped","-1"), ("border_checks","2"), ("peak_saved","33")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                runner.validate("v2", {**m,key:value})
        del m["qualification_ms"]
        with self.assertRaises(ValueError):
            runner.validate("v2", m)

    def test_missing_index_archives_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(RESULT_ROOT=tmp, SOURCE_RUN=str(Path(tmp)/"missing"))
            with patch.dict(os.environ,env), patch.object(runner.platform,"system",return_value="Linux"), \
                 patch.object(runner,"checked") as checked:
                self.assertEqual(runner.main(),1)
                checked.assert_not_called()
            with tarfile.open(next(Path(tmp).glob("*.tar.gz"))) as archive:
                status = next(n for n in archive.getnames() if n.endswith("/status.json"))
                self.assertFalse(json.load(archive.extractfile(status))["all_passed"])
                self.assertFalse(any(n.endswith((".bri",".mgi")) for n in archive.getnames()))

    def test_role_mismatch_rejects_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            index = case/"base.bri"
            index.write_bytes(b"fixture")
            def fake(prefix, cmd, limit):
                out = Path(cmd[-1])
                (out/"result-0.5-5.txt").write_bytes(b"clusters")
                (out/"roles-0.5-5.txt").write_bytes(b"wrong")
                return dict(status=0)
            (case/"result-0.5-5.txt").write_bytes(b"clusters")
            (case/"roles-0.5-5.txt").write_bytes(b"expected")
            source = dict(index=case, index_hashes={"base.bri":runner.digest(index)},
                          reference=runner.hashes(case,"0.5"))
            with patch.object(runner,"measured",fake), patch.object(runner,"validate"), \
                 self.assertRaisesRegex(RuntimeError,"hash mismatch"):
                runner.benchmark(Path("bin"), case, source, "A-B-A", "0.5", 60)

    @unittest.skipUnless(os.environ.get("ORDERED_BIN_DIR"), "requires compiled query programs")
    def test_archive_from_real_query_binaries(self):
        self.check_archive("v2", runner.PROGRAMS)

    @unittest.skipUnless(os.environ.get("V3A_BIN_DIR"), "requires compiled V3-A programs")
    def test_v3a_archive(self):
        self.check_archive("v3a", runner.V3_PROGRAMS)

    @unittest.skipUnless(os.environ.get("V3A4_BIN_DIR"), "requires compiled A4 programs")
    def test_v3a4_archive(self):
        self.check_archive("v3a4", runner.A4_PROGRAMS)

    @unittest.skipUnless(os.environ.get("V3A6_BIN_DIR"), "requires compiled A6 programs")
    def test_v3a6_archive(self):
        self.check_archive("v3a6", runner.A6_PROGRAMS)

    def check_archive(self, suite, programs):
        # Substitute only the Linux resource wrapper and the already completed build.
        binaries = Path(os.environ[{"v2":"ORDERED_BIN_DIR","v3a":"V3A_BIN_DIR",
                                    "v3a4":"V3A4_BIN_DIR","v3a6":"V3A6_BIN_DIR"}[suite]]).resolve()
        def local_measure(prefix, command, limit):
            log = prefix.with_suffix(".log")
            execute(command, log)
            return dict(runner.fields(log), status=0, max_rss_kb="1", elapsed_s=0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"synthetic-majority-source"
            source.mkdir()
            case = source/"toy"
            path = "A-B-A"
            labels = case/path
            labels.mkdir(parents=True)
            index = case/"index"/"base.bri"
            index.parent.mkdir()
            fixture = next(f for f in fixtures() if f["name"]=="overlapping_border")
            write_hin(case/"raw", *incidence(fixture["n"], fixture["edges"]))
            ext = ".exe" if os.name == "nt" else ""
            execute([binaries/("bri_build_core_index"+ext), case/"raw", index], case/"build.log")
            execute([binaries/("bri_query_ordered_v2"+ext),index,path,"0.5",5,labels],case/"ref.log")
            ref = runner.hashes(labels,"0.5")
            runner.save_json(source/"environment.json",
                             dict(version="majority_v1",mu=5,cases={"toy":[[path,"0.5"]]}))
            runner.save_json(source/"status.json",dict(all_passed=True,query_runs=3,offline_runs=3))
            runner.save_json(case/"index-hashes.json",{"base.bri":runner.digest(index)})
            runner.save_json(labels/"baseline.json",dict(result_sha256=ref["result"]))
            for label in ("control","majority"):
                runner.save_json(labels/(label+"-hashes.json"),ref)
            env = dict(RESULT_ROOT=tmp, SOURCE_RUN=str(source))
            with patch.dict(os.environ,env), patch.object(runner.platform,"system",return_value="Linux"), \
                 patch.dict(runner.CASES,{"toy":(path,"0.5")}, clear=True), \
                 patch.object(runner,"measured",local_measure), \
                 patch.object(runner,"build_and_verify",return_value=binaries):
                self.assertEqual(runner.main(suite),0)
            with tarfile.open(next(root.glob("*.tar.gz"))) as archive:
                paths = {Path(n).name:n for n in archive.getnames()}
                self.assertTrue(json.load(archive.extractfile(paths["status.json"]))["all_passed"])
                with io.TextIOWrapper(archive.extractfile(paths["summary.tsv"])) as table:
                    rows = list(csv.DictReader(table,delimiter="\t"))
                self.assertEqual([row["variant"] for row in rows],list(programs))
                baseline = {"v2":"prefix","v3a":"v2","v3a4":"v3a2","v3a6":"v3a4d"}[suite]
                self.assertEqual(float(rows[list(programs).index(baseline)]["speedup_vs_"+baseline]),1)
                if suite=="v3a6":
                    self.assertEqual(len(rows),6)
                    for key in ("mask_build_ms","mask_meta_bytes","mask_read_words",
                                "prefix_reads_saved_vs_v3a4d","full_checks_saved_vs_v3a4d"):
                        self.assertIn(key,rows[-1])
                    fields = runner.COMMON+runner.ORDERED+runner.MERGE+runner.A4_FIELDS+runner.A6_FIELDS
                    records = [dict(variant=r["variant"],**{k:(float if k.endswith("_ms") else int)(r[k])
                                                             for k in fields}) for r in rows]
                    for num,key in [(0,"mask_rows64"),(1,"mask_rejects"),(2,"mask_read_words"),
                                    (3,"mask_rows1024"),(4,"mask_skipped"),(5,"initial_accepts"),
                                    (5,"mask_mixed"),(5,"qualify_checks"),(4,"adaptive_full_checks")]:
                        bad = [dict(r) for r in records]
                        bad[num][key] += 1
                        with self.assertRaises(ValueError,msg=key):
                            runner.check_a6_counts(bad)
                if suite=="v3a4":
                    for key in ("budget_updates","qualify_prefix_reads","adaptive_full_checks",
                                "shared_entries_saved","initial_accepts","summary_bytes"):
                        self.assertIn(key,rows[0])
                    records = [dict(variant=r["variant"], **{k:int(r[k]) for k in
                               runner.COMMON+runner.ORDERED+runner.MERGE+runner.A4_FIELDS
                               if not k.endswith("_ms")}) for r in rows]
                    for key in ("qualify_checks","disjoint_rejects","budget_rejects",
                                "initial_accepts","qualify_full_checks","shared_entries_saved"):
                        bad = [dict(row) for row in records]
                        bad[1][key] += 1
                        with self.assertRaises(ValueError,msg=key):
                            runner.check_a4_counts(bad)
                self.assertEqual(rows[-1]["rechecks"],"0")
                self.assertTrue(all(label+".log" in paths for label in programs))
                self.assertFalse(any(n.endswith((".bri",".mgi",".txt")) for n in paths))

    @unittest.skipUnless(os.environ.get("ORDERED_BIN_DIR"), "requires compiled query programs")
    def test_v2_parameter_boundaries(self):
        binaries = Path(os.environ["ORDERED_BIN_DIR"])
        ext = ".exe" if os.name == "nt" else ""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            index = base/"base.bri"
            counts, relations = incidence(8, [(0,j) for j in range(1,8)])
            write_hin(base/"raw",counts,relations)
            execute([binaries/("bri_build_core_index"+ext),base/"raw",index],base/"build.log")
            cli = [binaries/(runner.PROGRAMS["v2"]+ext),index,"A-B-A"]
            for eps,mu,reason in [("18446744073709551617","5","epsilon"),
                                  ("0.00000000000000000001","5","epsilon"),
                                  ("0.5"," -1","mu"),("0.5","1","mu")]:
                execute([*cli,eps,mu,base/"invalid"],base/"invalid.log",reject_message=reason)
            rows = full_path_rows(counts,relations,"A-B-A")
            for eps in ("0.5", "0.5000000000000000001"):
                out = base/eps
                execute([*cli,eps,5,out],base/"valid.log")
                self.assertEqual(read_result(out/f"result-{eps}-5.txt",8),
                                 cluster_part(reference(rows,eps,5)))

    @unittest.skipUnless(os.environ.get("ORDERED_BIN_DIR"), "requires compiled query programs")
    def test_executables_against_projection(self):
        binaries = Path(os.environ["ORDERED_BIN_DIR"])
        def exe(name):
            return binaries/(name + (".exe" if os.name == "nt" else ""))
        with tempfile.TemporaryDirectory() as tmp:
            for number, case in enumerate(fixtures()):
                with self.subTest(fixture=case["name"]):
                    base = Path(tmp)/case["name"]
                    path = case.get("path","A-B-A")
                    eps, mu = case["epsilon"], case["mu"]
                    counts, relations = incidence(case["n"],case["edges"],case.get("duplicate",False))
                    rows = full_path_rows(counts,relations,path)
                    want = reference(rows,eps,mu)
                    write_hin(base/"raw",counts,relations)
                    index = base/"base.bri"
                    builder = "bri_build_core_index" if number%2 else "bri_build_index"
                    execute([exe(builder), base/"raw", index], base/"build.log")
                    before = runner.digest(index)
                    hashes = []
                    for label, name in runner.PROGRAMS.items():
                        out = base/label
                        execute([exe(name),index,path,eps,mu,out],base/(label+".log"))
                        result = read_result(out/f"result-{eps}-{mu}.txt", len(rows))
                        roles = read_roles(out/f"roles-{eps}-{mu}.txt", len(rows))
                        self.assertEqual(result,cluster_part(want))
                        self.assertEqual(roles["roles"],want["roles"])
                        self.assertEqual(roles["memberships"],want["memberships"])
                        hashes.append(runner.hashes(out,eps,mu))
                    self.assertTrue(all(h == hashes[0] for h in hashes))
                    self.assertEqual(before,runner.digest(index))

    @unittest.skipUnless(os.environ.get("V3A_BIN_DIR"), "requires compiled V3-A programs")
    def test_v3a_duplicate_postings_and_counter_audit(self):
        binaries = Path(os.environ["V3A_BIN_DIR"])
        ext = ".exe" if os.name == "nt" else ""
        postings = [[1,4],[0,1,3,4,6],[0,1,5,6],[1,5,7,8],[0,6,7]]
        pairs = [(u,w) for w, row in enumerate(postings) for u in row]
        graph = ([9,5],[(0,1,pairs+pairs[:2])])
        rows = full_path_rows(*graph,"A-B-A")
        eps = "0.8"
        truth = reference(rows,eps,5)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            index = base/"base.bri"
            write_hin(base/"raw",*graph)
            execute([binaries/("bri_build_core_index"+ext),base/"raw",index],base/"build.log")
            records = []
            for label,name in runner.V3_PROGRAMS.items():
                log, out = base/(label+".log"), base/label
                execute([binaries/(name+ext),index,"A-B-A",eps,5,out],log)
                self.assertEqual(read_result(out/"result-0.8-5.txt",9),cluster_part(truth))
                self.assertEqual(read_roles(out/"roles-0.8-5.txt",9)["roles"],truth["roles"])
                metrics = dict(runner.fields(log),status=0,max_rss_kb="1")
                values = runner.validate(label,metrics)
                records.append(dict(variant=label, **values))
            self.assertEqual([r["exact_similarity_checks"] for r in records],[17,10,3])
            self.assertEqual(records[-1]["disjoint_accepts"],3)
            self.assertEqual(records[-1]["disjoint_rejects"],4)
            runner.check_merge_counts(records)
            for field in ("disjoint_rejects","qualify_candidates","rechecks"):
                bad = [dict(row) for row in records]
                bad[-1][field] += 1
                with self.assertRaises(ValueError):
                    runner.check_merge_counts(bad)


if __name__ == "__main__":
    unittest.main()
