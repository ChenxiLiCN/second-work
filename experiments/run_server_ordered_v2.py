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


def validate(label, metrics):
    expected = dict(status=0, semantics_version="hinscan_nonindependent_v1", block_mode="9",
                    cache_budget_mib="32", mu=str(MU), mu_counts_self="1", pscan_other_mu=str(MU-1),
                    witness_prefix=str(int(label != "mode9")), witness_reuse="0", reverse_witness="0")
    ordered = label in V3_PROGRAMS
    if ordered:
        expected["algorithm"] = "ordered_" + label
    elif "algorithm" in metrics:
        raise ValueError("unexpected experimental executable")
    for key, value in expected.items():
        if metrics.get(key) != value:
            raise ValueError(f"{label}: incorrect {key}: {metrics.get(key)}")
    values = {}
    for key in COMMON + (ORDERED + MERGE if ordered else ()):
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


def check_merge_counts(rows):
    reference = next(r for r in rows if r["variant"] == "v2")
    for r in rows:
        label = r["variant"]
        for key in ("target_vertices","qualify_candidates","connect_candidates","border_candidates",
                    "qualify_checks","connect_checks","border_checks","candidate_posting_entries_read",
                    "incoming_decisions","covered_pairs","cut_skipped","same_component","peak_saved",
                    "block_core_vertices","rechecks","spilled_rows"):
            if r[key] != reference[key]:
                raise ValueError(f"{label}: scheduling mismatch in {key}")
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


def benchmark(bin_dir, case, source, path, epsilon, limit, suite="v2"):
    index = source["index"]/"base.bri"
    rows = []
    programs = V3_PROGRAMS if suite == "v3a" else PROGRAMS
    try:
        for label, executable in programs.items():
            with tempfile.TemporaryDirectory(dir=case, prefix=label+"-") as tmp:
                m = measured(case/label, [bin_dir/executable,index,path,epsilon,MU,tmp], limit)
                if m["status"] != 0:
                    raise RuntimeError(f"{label} exited with status {m['status']}")
                values = validate(label, m)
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
    baseline = "v2" if suite == "v3a" else "prefix"
    reference = next(row for row in rows if row["variant"] == baseline)
    for row in rows:
        row["online_compute_s"] = row["online_compute_ms"]/1000
        row["speedup_vs_"+baseline] = reference["online_compute_ms"]/row["online_compute_ms"]
    return rows


def build_and_verify(build, run, jobs, suite):
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    targets = set(PROGRAMS.values())
    if suite == "v3a":
        targets.update(V3_PROGRAMS.values())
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
    programs = {"v2":PROGRAMS, "v3a":V3_PROGRAMS}[suite]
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
