#!/usr/bin/env python3
"""Fixed A5-1024 ablation matrix, two opposite orders, one verified BRI per graph."""
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_ablation import fields
from run_server_majority import ROOT, MU, checked, digest, hashes, measured, save_json, write_table
from run_server_majority_diagnosis import CASES, find_source
from run_server_ordered_v2 import COMMON, MERGE, ORDERED, A4_FIELDS, A6_FIELDS, check_cache_counts


ARMS = ("full","no_endpoint","no_containment","lean","no_owner_upper","no_owner",
        "no_largest","no_budget","no_budget_shared","no_mask","no_budget_mask",
        "no_owner_mask","no_seed","no_star","no_reuse","force_prefix")
NO_MASK = {"no_mask","no_budget_mask","no_owner_mask"}
SCHEDULE = {"no_seed","no_star","no_reuse"}
KEYS = COMMON+MERGE+ORDERED+A4_FIELDS+A6_FIELDS+("adaptive_generation_ms","adaptive_streaming_ms")
INVARIANTS = tuple(k for k in KEYS if not k.endswith("_ms") and k!="max_rss_kb")
DIRECT = ("posting_accepts","disjoint_accepts","disjoint_rejects","endpoint_accepts",
          "containment_accepts","initial_accepts","mask_rejects","exact_similarity_checks")


def metrics(arm,m):
    expected = dict(status=0,algorithm="ordered_a5_components",component_arm=arm,
                    semantics_version="hinscan_nonindependent_v1",mu="5",mu_counts_self="1",
                    pscan_other_mu="4",cache_budget_mib="32",block_mode="9",witness_prefix="1",
                    reverse_witness="0",witness_reuse="0",early_probes="0",early_skips="0")
    for k,value in expected.items():
        if m.get(k)!=value:
            raise ValueError(f"{arm}: invalid {k} {m.get(k)}")
    row = dict(variant=arm)
    for k in KEYS:
        v = (float if k.endswith("_ms") else int)(m[k])
        if not math.isfinite(v) or v<0:
            raise ValueError(f"{arm}: bad {k}")
        row[k]=v
    if not row["online_compute_ms"] or not row["max_rss_kb"]:
        raise ValueError(f"{arm}: missing time or RSS")
    check_cache_counts(row)
    return row


def validate_set(records):
    if set(records)!=set(ARMS):
        raise ValueError("incomplete A5 matrix")
    base=records["full"]
    n=base["target_vertices"]
    for arm,r in records.items():
        def zero(*keys):
            if any(r[k] for k in keys):
                raise ValueError(f"{arm}: unexpected {keys}")
        if r["variant"]!=arm or any(r[k]!=base[k] for k in
                ("target_vertices","projected_edges","used_roundtrip_metadata","core_vertices","clusters")):
            raise ValueError(f"{arm}: graph or output changed")
        zero("rechecks","spilled_rows","certificate_entries","certificate_bytes")
        if arm=="no_reuse":
            zero("positive_bytes","covered_pairs","positive_capacity","peak_saved","cut_skipped")
        elif r["positive_capacity"]!=4 or r["peak_saved"]>4*n:
            raise ValueError(f"{arm}: invalid positive storage")
        if arm=="no_seed":
            zero("block_core_vertices")
        if arm=="no_star":
            zero("block_prefix_entries_skipped")
        if arm in NO_MASK:
            zero(*A6_FIELDS)
        elif (r["mask_rows1024"]!=n or r["mask_read_words"]!=32*r["mask_tests"]
              or r["mask_tests"]!=r["mask_rejects"]+r["exact_similarity_checks"]):
            raise ValueError(f"{arm}: mask accounting")
        if arm in ("no_endpoint","lean"):
            zero("endpoint_accepts")
            if r["summary_bytes"]+4*n!=base["summary_bytes"]:
                raise ValueError(f"{arm}: owner IDs retained")
        if arm in ("no_containment","lean"):
            zero("containment_accepts")
        if arm=="no_largest":
            zero("posting_accepts")
        if arm=="no_owner_upper":
            zero("disjoint_rejects")
        if arm in ("no_owner","no_owner_mask"):
            zero("disjoint_accepts","disjoint_rejects","endpoint_accepts")
        if arm in ("no_budget","no_budget_shared","no_budget_mask"):
            zero("initial_accepts","budget_updates","budget_accepts","budget_rejects")
        if arm=="no_budget_shared":
            zero("shared_entries_saved")
        if arm=="force_prefix" and (r["witness_bound_checks"]+r["adaptive_pair_bound_hits"]+
                r["adaptive_equal_factor_checks"]!=r["exact_similarity_checks"]):
            raise ValueError("force_prefix: cache requests bypassed witness checks")
        if arm not in SCHEDULE:
            for k in ("qualify_candidates","connect_candidates","border_candidates","qualify_checks",
                      "connect_checks","border_checks","incoming_decisions","covered_pairs","cut_skipped",
                      "same_component","peak_saved","candidate_posting_entries_read","block_core_vertices"):
                if r[k]!=base[k]:
                    raise ValueError(f"{arm}: scheduling mismatch in {k}")
            if sum(r[k] for k in DIRECT)!=sum(base[k] for k in DIRECT):
                raise ValueError(f"{arm}: decision count mismatch")
    for masked,unmasked in (("full","no_mask"),("no_owner","no_owner_mask"),("no_budget","no_budget_mask")):
        a,b=records[masked],records[unmasked]
        if a["exact_similarity_checks"]+a["mask_rejects"]!=b["exact_similarity_checks"]:
            raise ValueError("mask comparison inconsistent: "+masked)
    for arm in ("no_budget","no_budget_shared"):
        r=records[arm]
        if (r["mask_rejects"]!=base["mask_rejects"] or
            r["exact_similarity_checks"]!=base["exact_similarity_checks"]+base["initial_accepts"]):
            raise ValueError(f"{arm}: changed an unrelated filter")
    if not 0<=records["no_endpoint"]["exact_similarity_checks"]-base["exact_similarity_checks"]<=base["endpoint_accepts"]:
        raise ValueError("endpoint ablation exceeded its opportunity count")


def compile_suite(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","verify_adaptive_fli",
             "bri_build_index","bri_build_core_index","bri_query_ordered_v3a5_1024",
             "bri_query_ordered_a5_components"],run/"build.log")
    binaries=build/"bin"
    with tempfile.TemporaryDirectory(dir=run) as tmp:
        checked([binaries/"verify_adaptive_fli",tmp],run/"verify.log")
    report=fields(run/"verify.log")
    if (report.get("all_passed")!="1" or int(report.get("component_variants",0))!=len(ARMS)
            or int(report.get("component_runs",0))<len(ARMS)*500):
        raise RuntimeError("incomplete C++ component regression")
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_a5_components.py","-v"],check=True,stdout=log,
                       stderr=subprocess.STDOUT,env=dict(os.environ,A5_COMPONENT_BIN=str(binaries)))
    return binaries/"bri_query_ordered_a5_components"


def experiment(program,case,source,path,eps,limit):
    index=source["index"]/"base.bri"
    rounds=[]
    try:
        for turn,order in enumerate((ARMS,ARMS[::-1]),1):
            records={}
            for position,arm in enumerate(order,1):
                prefix=case/f"{turn}-{arm}"
                print(f"[{case.name} {turn}/2 {position}/{len(order)}] {arm}",flush=True)
                with tempfile.TemporaryDirectory(dir=case) as tmp:
                    m=measured(prefix,[program,index,path,eps,MU,tmp,arm],limit)
                    values=metrics(arm,m)
                    actual=hashes(Path(tmp),eps)
                    save_json(case/(prefix.name+"-hashes.json"),actual)
                    if actual!=source["reference"]:
                        raise ValueError(f"{arm}: result or role hash mismatch")
                records[arm]=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU,
                                  round=turn,position=position,**values)
            validate_set(records)
            rounds.append(records)
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed during ablation")
    for arm in ARMS:
        for key in INVARIANTS:
            if rounds[0][arm][key]!=rounds[1][arm][key]:
                raise ValueError(f"unstable work counter: {arm} {key}")
    return rounds


def summarize(rounds):
    def avg(name,key):
        return sum(r[name][key] for r in rounds)/len(rounds)
    for arm in ARMS:
        summary=dict(rounds[0][arm])
        for key in ("round","position"):
            summary.pop(key)
        for key in KEYS:
            if key.endswith("_ms"):
                summary[key]=avg(arm,key)
        summary["max_rss_kb"]=max(r[arm]["max_rss_kb"] for r in rounds)
        summary["time_ratio_to_full"]=avg(arm,"online_compute_ms")/avg("full","online_compute_ms")
        for key in ("exact_similarity_checks","witness_entries_read","adaptive_full_checks",
                    "candidate_posting_entries_read","summary_bytes","mask_data_bytes"):
            summary["delta_"+key]=summary[key]-rounds[0]["full"][key]
        yield summary


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data ablations on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a5-components")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a5-components-")))
    print("Results:",run,flush=True)
    rows,summary,errors=[],[],[]
    try:
        source,sources=find_source(root,base_only=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("positive LIMIT_SECONDS required")
        print("Verified BRI source:",source,flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a5_components",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,arms=ARMS,orders=[ARMS,ARMS[::-1]],
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="online_compute_ms includes FLI and masks, "
                    "excludes BRI load and output. Summary uses mean times, maximum RSS, invariant work."))
        program=compile_suite(build,run)
        for name,(path,eps) in CASES.items():
            case=run/name
            case.mkdir()
            try:
                rounds=experiment(program,case,sources[name],path,eps,limit)
                rows.extend(row for rep in rounds for row in rep.values())
                summary.extend(summarize(rounds))
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"runs.tsv",rows)
            write_table(run/"summary.tsv",summary)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(rows)!=2*len(CASES)*len(ARMS):
            errors.append(f"Incomplete: {len(rows)} validated runs")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_runs=len(rows),validated_rows=len(summary)))
        archive=Path(str(run)+".tar.gz")
        with tarfile.open(archive,"w:gz") as out:
            for p in sorted(run.rglob("*")):
                if p.is_file() and p.suffix in (".json",".tsv",".log",".time"):
                    out.add(p,arcname=str(Path(run.name)/p.relative_to(run)))
        for error in errors:
            print("ERROR:",error,flush=True)
        print("Send this archive:",archive,flush=True)
    return int(bool(errors))


if __name__=="__main__":
    raise SystemExit(main())
