#!/usr/bin/env python3
"""Run mode 9, Prefix and ordered V2 once on the same verified BRI per dataset."""
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_ablation import ROOT, checked, digest, fields
from run_server_core import save_json, write_table
from run_server_majority import MU, hashes, measured
from run_server_majority_diagnosis import CASES, find_source


PROGRAMS = {"mode9": "bri_query_core_connectivity",
            "prefix": "bri_query_core_witness_prefix",
            "v2": "bri_query_ordered_v2"}
V3_PROGRAMS = {label: "bri_query_ordered_" + label for label in ("v2","v3a1","v3a2")}
A4_PROGRAMS = {label: "bri_query_ordered_" + label for label in ("v3a2","v3a4s","v3a4d")}
A6_PROGRAMS = {label: "bri_query_ordered_" + label for label in
               ("v3a4d","v3a5_64","v3a5_256","v3a5_1024","v3a6a","v3a6b")}
SUITES = {"v2":PROGRAMS, "v3a":V3_PROGRAMS, "v3a4":A4_PROGRAMS, "v3a6":A6_PROGRAMS}
BASELINES = {"v2":"prefix", "v3a":"v2", "v3a4":"v3a2", "v3a6":"v3a4d"}
A6_FIELDS = ("mask_build_ms","mask_rows0","mask_rows64","mask_rows256","mask_rows1024",
             "mask_data_bytes","mask_meta_bytes","mask_partition_bytes","mask_build_entries",
             "mask_build_words","mask_partition_updates","mask_tests","mask_skipped","mask_mixed",
             "mask_read_words","mask_rejects","mask_qualify_rejects","mask_connect_rejects",
             "mask_border_rejects")
A4_FIELDS = ("endpoint_accepts","containment_accepts","initial_accepts","qualify_prefix_checks",
             "qualify_prefix_reads","qualify_full_checks","shared_entries_saved","budget_updates",
             "budget_accepts","budget_rejects","witness_bound_checks","witness_bound_accepts",
             "witness_bound_rejects","adaptive_full_checks","adaptive_list_checks","adaptive_bitmap_checks",
             "adaptive_streaming_checks","adaptive_streaming_entries","adaptive_intersection_units",
             "adaptive_hits","adaptive_misses","adaptive_evictions","adaptive_posting_entries",
             "adaptive_peak_bytes","adaptive_pair_bound_hits","adaptive_equal_factor_checks","activation_calls")
MERGE = ("summary_ms", "summary_bytes", "posting_accepts", "disjoint_accepts",
         "disjoint_rejects", "qualify_predicates")
COMMON = ("online_compute_ms", "query_call_ms", "on_demand_fli_build_ms",
          "online_with_output_ms", "block_discovery_ms", "role_ms", "max_rss_kb",
          "certificate_entries", "certificate_bytes", "adaptive_workspace_bytes",
          "candidate_vertices_emitted", "candidate_posting_entries_read",
          "exact_similarity_checks", "witness_entries_read", "witness_prefix_stops",
          "witness_prefix_resumes", "core_vertices", "clusters", "projected_edges",
          "block_core_vertices", "block_prefix_entries_skipped", "used_roundtrip_metadata")
ORDERED = ("target_vertices", "order_ms", "qualification_ms", "connection_ms", "membership_ms",
           "qualify_checks", "connect_checks", "border_checks", "qualify_candidates",
           "connect_candidates", "border_candidates", "incoming_decisions", "covered_pairs",
           "cut_skipped", "same_component", "positive_capacity", "peak_saved", "positive_bytes",
           "boundary_bytes", "order_bytes", "core_view_bytes", "spilled_rows", "spill_owned_pairs",
           "rechecks", "connect_rechecks", "border_rechecks")


def validate(label, metrics, suite="v2"):
    expected = dict(status=0, semantics_version="hinscan_nonindependent_v1", block_mode="9",
                    cache_budget_mib="32", mu=str(MU), mu_counts_self="1", pscan_other_mu=str(MU-1),
                    witness_prefix=str(int(label != "mode9")), witness_reuse="0", reverse_witness="0")
    ordered = label in V3_PROGRAMS or label in A4_PROGRAMS or label in A6_PROGRAMS
    if ordered:
        expected["algorithm"] = "ordered_" + label
    elif "algorithm" in metrics:
        raise ValueError("unexpected experimental executable")
    for key, value in expected.items():
        if metrics.get(key) != value:
            raise ValueError(f"{label}: incorrect {key}: {metrics.get(key)}")
    values = {}
    keys = COMMON + (ORDERED + MERGE if ordered else ())
    if suite in ("v3a4","v3a6"):
        keys += A4_FIELDS
    if suite=="v3a6":
        keys += A6_FIELDS
    for key in keys:
        try:
            convert = float if key.endswith("_ms") else int
            value = convert(metrics[key])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{label}: missing or invalid {key}") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{label}: invalid {key}")
        values[key] = value
    if not values["online_compute_ms"] or not values["max_rss_kb"]:
        raise ValueError(f"{label}: missing time or memory measurement")
    if ordered:
        if any(values[k] for k in ("certificate_entries","certificate_bytes","spilled_rows",
                                   "spill_owned_pairs","rechecks","connect_rechecks","border_rechecks")):
            raise ValueError(f"{label}: unexpected global edge table, overflow or replay at mu=5")
        n = values["target_vertices"]
        if (values["positive_capacity"] != 4 or values["peak_saved"] > 4*n
                or values["positive_bytes"] < 16*n or values["boundary_bytes"] == 0):
            raise ValueError(f"{label}: invalid four-slot storage")
        decisions = sum(values[k] for k in ("qualify_checks","connect_checks","border_checks"))
        skipped = sum(values[k] for k in ("incoming_decisions","covered_pairs","same_component"))
        candidates = sum(values[k] for k in ("qualify_candidates","connect_candidates","border_candidates"))
        if (values["candidate_vertices_emitted"] != candidates or candidates != decisions+skipped
                or not values["exact_similarity_checks"] <= decisions <= values["projected_edges"]):
            raise ValueError(f"{label}: inconsistent pair accounting")
        values["pair_decisions"] = decisions
    return values


def check_schedule(rows, reference):
    for r in rows:
        label = r["variant"]
        for key in ("target_vertices","qualify_candidates","connect_candidates","border_candidates",
                    "qualify_checks","connect_checks","border_checks","candidate_posting_entries_read",
                    "incoming_decisions","covered_pairs","cut_skipped","same_component","peak_saved",
                    "block_core_vertices","rechecks","spilled_rows"):
            if r[key] != reference[key]:
                raise ValueError(f"{label}: scheduling mismatch in {key}")


def check_merge_counts(rows):
    reference = next(r for r in rows if r["variant"] == "v2")
    check_schedule(rows,reference)
    for r in rows:
        label = r["variant"]
        if label != "v3a2" and any(r[k] for k in ("disjoint_accepts","disjoint_rejects",
                                                 "summary_bytes","summary_ms")):
            raise ValueError(f"{label}: unexpected disjoint bounds")
        if label == "v3a2" and r["summary_bytes"] < 4*r["target_vertices"]:
            raise ValueError("missing V3-A2 summary")
        bypass = r["posting_accepts"] + r["disjoint_accepts"] + r["disjoint_rejects"]
        if (r["qualify_predicates"] > r["qualify_checks"]
                or r["qualify_predicates"] > r["exact_similarity_checks"]
                or r["qualify_predicates"] + bypass != reference["qualify_predicates"]
                or r["exact_similarity_checks"] + bypass != reference["exact_similarity_checks"]):
            raise ValueError(f"{label}: inconsistent predicate savings")
        r["bypassed_predicates"] = bypass
    if rows[1]["posting_accepts"] != rows[2]["posting_accepts"]:
        raise ValueError("largest-posting decisions differ across V3-A variants")


def check_cache_counts(r):
    label = r["variant"]
    full = r["adaptive_list_checks"]+r["adaptive_bitmap_checks"]+r["adaptive_streaming_checks"]
    resolved = r["witness_bound_accepts"]+r["witness_bound_rejects"]
    if (r["adaptive_full_checks"] != full
            or r["qualify_full_checks"] > min(full,r["qualify_predicates"])
            or full-r["qualify_full_checks"] > r["exact_similarity_checks"]-r["qualify_predicates"]
            or resolved > r["witness_bound_checks"]
            or full+resolved+r["adaptive_pair_bound_hits"]+r["adaptive_equal_factor_checks"]
               != r["exact_similarity_checks"]
            or r["qualify_prefix_checks"] > min(r["witness_bound_checks"],r["qualify_predicates"])
            or r["qualify_prefix_reads"] > r["witness_entries_read"]
            or r["budget_accepts"] > r["witness_bound_accepts"]
            or r["budget_rejects"] > r["witness_bound_rejects"]
            or r["budget_accepts"]+r["budget_rejects"] > r["budget_updates"]
            or (not r["qualify_prefix_checks"] and (r["budget_updates"] or r["shared_entries_saved"]))):
        raise ValueError(f"{label}: inconsistent cache counters")


def check_a4_counts(rows):
    if [r["variant"] for r in rows] != list(A4_PROGRAMS):
        raise ValueError("missing or reordered A4 controls")
    base, shared, duplicate = rows
    check_schedule(rows,base)
    for r in rows:
        label = r["variant"]
        for key in ("posting_accepts","disjoint_accepts","disjoint_rejects"):
            if r[key] != base[key]:
                raise ValueError(f"{label}: A2 decision mismatch in {key}")
        if r is not base and any(r[k] != shared[k] for k in ("endpoint_accepts","containment_accepts")):
            raise ValueError("A4 direct decisions differ")
        if r is base and any(r[k] for k in ("endpoint_accepts","containment_accepts","shared_entries_saved")):
            raise ValueError("A2 used A4 evidence")
        if r is not duplicate and any(r[k] for k in ("initial_accepts","budget_updates",
                                                      "budget_accepts","budget_rejects")):
            raise ValueError("unexpected duplicate budget")
        bypass = r["endpoint_accepts"] + r["containment_accepts"] + r["initial_accepts"]
        if any(r[k]+bypass != base[k] for k in ("qualify_predicates","exact_similarity_checks")):
            raise ValueError(f"{label}: inconsistent A4 predicate savings")
        check_cache_counts(r)
        r["bypassed_predicates"] = bypass
        r["prefix_reads_saved_vs_v3a2"] = base["witness_entries_read"]-r["witness_entries_read"]
        r["full_checks_saved_vs_v3a2"] = base["adaptive_full_checks"]-r["adaptive_full_checks"]
    n = base["target_vertices"]
    if (base["summary_bytes"] < 4*n or shared["summary_bytes"] < base["summary_bytes"]+4*n
            or duplicate["summary_bytes"] < shared["summary_bytes"]+8*n):
        raise ValueError("incomplete A4 summary arrays")


def check_a6_counts(rows):
    if [r["variant"] for r in rows]!=list(A6_PROGRAMS):
        raise ValueError("missing or reordered A6 controls")
    base = rows[0]
    check_schedule(rows,base)
    if any(base[k] for k in A6_FIELDS):
        raise ValueError("A4-D baseline unexpectedly built a mask")
    for r in rows:
        label = r["variant"]
        for key in ("summary_bytes","posting_accepts","disjoint_accepts","disjoint_rejects",
                    "endpoint_accepts","containment_accepts","initial_accepts"):
            if r[key]!=base[key]:
                raise ValueError(f"{label}: changed A4-D decision or storage in {key}")
        tests, skipped, rejected = (r[k] for k in ("mask_tests","mask_skipped","mask_rejects"))
        phase = sum(r["mask_"+p+"_rejects"] for p in ("qualify","connect","border"))
        if (rejected!=phase or rejected>tests or r["mask_mixed"]>tests
                or r["exact_similarity_checks"]+rejected!=base["exact_similarity_checks"]
                or r["qualify_predicates"]+r["mask_qualify_rejects"]!=base["qualify_predicates"]
                or r["mask_qualify_rejects"]>base["qualify_predicates"]
                or r["mask_connect_rejects"]>r["connect_checks"]
                or r["mask_border_rejects"]>r["border_checks"]):
            raise ValueError(f"{label}: mask decision accounting")
        if r is not base:
            n = r["target_vertices"]
            widths = (0,64,256,1024)
            data = sum(r["mask_rows"+str(w)]*(w//8) for w in widths)
            if (tests+skipped!=base["exact_similarity_checks"]
                    or sum(r["mask_rows"+str(w)] for w in widths)!=n
                    or r["mask_data_bytes"]<data or r["mask_meta_bytes"]<2*n+r["mask_partition_bytes"]
                    or not 2*tests<=r["mask_read_words"]<=32*tests
                    or (not r["mask_rows0"] and skipped)):
                raise ValueError(f"{label}: invalid row sizes or read counts")
            if label.startswith("v3a5_"):
                bits = int(label.split("_")[-1])
                if (r["mask_rows"+str(bits)]!=n or r["mask_mixed"]
                        or r["mask_read_words"]!=2*tests*(bits//64)):
                    raise ValueError(f"{label}: invalid fixed width")
            if label=="v3a6b":
                if r["mask_partition_bytes"]<24*n:
                    raise ValueError("missing A6-B partition counters")
                for key in ("mask_rows0","mask_rows64","mask_rows256","mask_rows1024",
                            "mask_tests","mask_skipped","mask_mixed","mask_read_words",
                            "mask_build_words","mask_build_entries","mask_data_bytes"):
                    if r[key]!=rows[-2][key]:
                        raise ValueError(f"adaptive masks disagree on {key}")
            elif r["mask_partition_bytes"] or r["mask_partition_updates"]:
                raise ValueError(f"{label}: unexpected partitions")
        check_cache_counts(r)
        r["mask_total_bytes"] = r["mask_data_bytes"]+r["mask_meta_bytes"]
        r["prefix_reads_saved_vs_v3a4d"] = base["witness_entries_read"]-r["witness_entries_read"]
        r["full_checks_saved_vs_v3a4d"] = base["adaptive_full_checks"]-r["adaptive_full_checks"]
    if not (rows[1]["mask_rejects"] <= rows[2]["mask_rejects"] <= rows[3]["mask_rejects"]
            and rows[4]["mask_rejects"] <= rows[3]["mask_rejects"]
            and rows[4]["mask_rejects"] <= rows[5]["mask_rejects"]):
        raise ValueError("nested masks or partition bounds violated dominance")


def benchmark(bin_dir, case, source, path, epsilon, limit, suite="v2"):
    index = source["index"]/"base.bri"
    rows = []
    programs = SUITES[suite]
    try:
        for label, executable in programs.items():
            with tempfile.TemporaryDirectory(dir=case, prefix=label+"-") as tmp:
                m = measured(case/label, [bin_dir/executable,index,path,epsilon,MU,tmp], limit)
                if m["status"] != 0:
                    raise RuntimeError(f"{label} exited with status {m['status']}")
                values = validate(label, m, suite)
                actual = hashes(Path(tmp), epsilon)
                save_json(case/(label+"-hashes.json"),actual)
                if actual != source["reference"]:
                    raise RuntimeError(f"{label}: result or role hash mismatch")
                rows.append(dict(dataset=case.name, meta_path=path, epsilon=epsilon, mu=MU,
                                 variant=label, index_bytes=index.stat().st_size,
                                 elapsed_s=m["elapsed_s"], **values))
    finally:
        if digest(index) != source["index_hashes"]["base.bri"]:
            raise RuntimeError("BRI hash changed during benchmark")
    for key in ("projected_edges","used_roundtrip_metadata","core_vertices","clusters"):
        if len({row[key] for row in rows}) != 1:
            raise ValueError(f"query disagreement: {key}")
    if suite == "v3a":
        check_merge_counts(rows)
    elif suite == "v3a4":
        check_a4_counts(rows)
    elif suite == "v3a6":
        check_a6_counts(rows)
    baseline = BASELINES[suite]
    reference = next(row for row in rows if row["variant"] == baseline)
    for row in rows:
        row["online_compute_s"] = row["online_compute_ms"]/1000
        row["speedup_vs_"+baseline] = reference["online_compute_ms"]/row["online_compute_ms"]
    return rows


def build_and_verify(build, run, jobs, suite):
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    targets = set(PROGRAMS.values())
    targets.update(SUITES[suite].values())
    checked(["cmake","--build",build,"--parallel",jobs,"--target",*sorted(targets),
             "verify_adaptive_fli","bri_build_index","bri_build_core_index"],run/"build.log")
    binaries = build/"bin"
    with tempfile.TemporaryDirectory(dir=run) as fixture:
        checked([binaries/"verify_adaptive_fli",fixture],run/"verify.log")
    report = fields(run/"verify.log")
    if (report.get("all_passed") != "1" or int(report.get("ordered_v2_cases",0)) < 3600
            or report.get("ordered_v2_spill_cases") != "2"):
        raise RuntimeError("incomplete C++ regression")
    env = dict(os.environ,ORDERED_BIN_DIR=str(binaries))
    env.pop("V3A4_BIN_DIR",None)
    env.pop("V3A6_BIN_DIR",None)
    if suite == "v3a6":
        if (report.get("ordered_v3a6_variants")!="5" or report.get("ordered_v3a6_spill_cases")!="10"
                or int(report.get("ordered_v3a6_cases",0))!=5*int(report["ordered_v2_cases"])
                or report.get("a4_prefix_verified")!="1"
                or any(int(report.get("mask_audit_"+key,0))<=0
                       for key in ("pairs","mixed","skipped","tighter","repeats"))):
            raise RuntimeError("incomplete A6 regression")
        env["V3A6_BIN_DIR"] = str(binaries)
    if suite == "v3a4":
        if (report.get("ordered_v3a4_spill_cases") != "4" or report.get("a4_prefix_verified") != "1"
                or any(report.get("ordered_"+v+"_cases") != report["ordered_v2_cases"]
                       for v in A4_PROGRAMS)):
            raise RuntimeError("incomplete A4 regression")
        env["V3A4_BIN_DIR"] = str(binaries)
    if suite == "v3a":
        if (report.get("ordered_v3a_spill_cases") != "4" or
                any(report.get("ordered_"+v+"_cases") != report["ordered_v2_cases"]
                    for v in ("v3a1","v3a2"))):
            raise RuntimeError("incomplete V3-A regression")
        env["V3A_BIN_DIR"] = str(binaries)
    else:
        env.pop("V3A_BIN_DIR",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_ordered_v2.py","-v"], env=env,
                       check=True,stdout=log,stderr=subprocess.STDOUT)
    return binaries


def main(suite="v2"):
    programs = SUITES[suite]
    if platform.system() != "Linux":
        raise RuntimeError("Run the real-data benchmark on Linux")
    root = Path(os.environ.get("RESULT_ROOT",ROOT/"server-results")).resolve()
    build = Path(os.environ.get("BUILD_DIR",ROOT/f"build-linux-ordered-{suite}")).resolve()
    jobs = int(os.environ.get("BUILD_JOBS","2"))
    limit = int(os.environ.get("LIMIT_SECONDS","7200"))
    if min(jobs,limit) < 1:
        raise ValueError("positive BUILD_JOBS and LIMIT_SECONDS required")
    root.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=time.strftime(f"%Y%m%d-%H%M%S-ordered-{suite}-"),dir=root))
    print("Results:",run,flush=True)
    rows, errors = [], []
    try:
        original, sources = find_source(root,base_only=True)
        print("Verified BRI source:",original,flush=True)
        provenance = {str(p.relative_to(ROOT)):digest(p) for folder in (ROOT/"src",ROOT/"experiments")
                      for p in folder.rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"] = digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="ordered_"+suite,source_run=str(original),
                  cases=CASES,mu=MU,repeats=1,programs=programs,platform=platform.platform(),
                  source_sha256=provenance,inputs={n:dict(bri=s["index_hashes"]["base.bri"],
                  reference=s["reference"]) for n,s in sources.items()},
                  timing="One run in listed order. Online includes FLI and the whole query, excludes BRI load "
                         "and output. elapsed_s includes process overhead and IO. Offline index reused.",
                  counters="Ordered pair_decisions includes automatic positives. exact_similarity_checks counts "
                           "cache predicate requests. cut_skipped counts posting entries beyond orientation "
                           "and star skips. summary_ms is included in online time and separate from "
                           "qualification_ms. Memory columns are components. Use max_rss_kb for process peak."))
        binaries = build_and_verify(build,run,jobs,suite)
        for name,(path,eps) in CASES.items():
            print(f"[{name}] {', '.join(programs)}",flush=True)
            case = run/name
            case.mkdir()
            try:
                rows.extend(benchmark(binaries,case,sources[name],path,eps,limit,suite))
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"summary.tsv",rows)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(rows) != len(CASES)*len(programs):
            errors.append(f"Incomplete: {len(rows)} validated runs")
        write_table(run/"summary.tsv",rows)
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,validated_runs=len(rows)))
        archive = Path(str(run)+".tar.gz")
        with tarfile.open(archive,"w:gz") as out:
            for p in sorted(run.rglob("*")):
                if p.is_file() and p.suffix in (".json",".tsv",".log",".time"):
                    out.add(p,arcname=str(Path(run.name)/p.relative_to(run)))
        for error in errors:
            print("ERROR:",error,flush=True)
        print("Send this archive:",archive,flush=True)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
