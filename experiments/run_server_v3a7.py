#!/usr/bin/env python3
"""A5-1024 block opportunity audit and a separate timed pre-heap filter."""
import csv
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_majority import ROOT, MU, checked, digest, hashes, measured, save_json, write_table
from run_server_majority_diagnosis import CASES, find_source
from run_server_ordered_v2 import A4_FIELDS, A6_FIELDS, COMMON, MERGE, ORDERED


PAIR = ("v3a5_1024","v3a7cut")
METRICS = COMMON+ORDERED+MERGE+A4_FIELDS+A6_FIELDS+("early_probes","early_skips")


def check_pair(base,cut,probe,counts):
    for label,m in zip(PAIR,(base,cut)):
        if (m["algorithm"]!="ordered_"+label or m["mu"]!="5" or m["cache_budget_mib"]!="32"
                or m["mask_rows1024"]!=m["target_vertices"] or m["mu_counts_self"]!="1"
                or m["witness_prefix"]!="1" or m["block_mode"]!="9"):
            raise ValueError("wrong A7 pairing")
    for key in ("qualify_candidates","incoming_decisions","qualify_checks","qualify_predicates",
                "mask_qualify_rejects","mask_tests","witness_entries_read","adaptive_full_checks"):
        if base[key]!=probe[key]:
            raise ValueError("probe disagrees with A5: "+key)
    excluded = {"incoming_decisions","qualify_candidates","candidate_vertices_emitted",
                "candidate_posting_entries_read","early_probes","early_skips","max_rss_kb"}
    for k in METRICS:
        if not k.endswith("_ms") and k not in excluded and base[k]!=cut[k]:
            raise ValueError("pre-heap filter changed "+k)
    incoming = int(base["incoming_decisions"])
    removed = int(base["candidate_posting_entries_read"])-int(cut["candidate_posting_entries_read"])
    if (int(cut["incoming_decisions"]) or int(base["early_skips"]) or int(base["early_probes"])
            or int(base["qualify_candidates"])-int(cut["qualify_candidates"])!=incoming
            or int(base["candidate_vertices_emitted"])-int(cut["candidate_vertices_emitted"])!=incoming
            or removed!=int(counts["incoming_copies"])
            or not incoming<=removed<=int(cut["early_skips"])<=int(cut["early_probes"])):
        raise ValueError("pre-heap count mismatch")


def validate(m,rows):
    if m.get("algorithm")!="a7_opportunity" or m.get("all_passed")!="1":
        raise ValueError("incomplete A7 probe")
    rules = ("ideal","safe","or","lane","cut")
    if [(int(r["k"]),r["rule"]) for r in rows]!=[(k,r) for k in (4,8,16) for r in rules]:
        raise ValueError("missing block sizes or rules")
    for start in range(0,15,5):
        group = []
        for row in rows[start:start+5]:
            r = {k:int(v) for k,v in row.items() if k!="rule"}
            group.append(r)
            if (any(v<0 for k,v in r.items() if k!="net_words")
                    or not int(m["incoming_decisions"])<=r["incoming_copies"]<=r["earlier_copies"]<=r["live_copies"]
                    or r["live_copies"]<int(m["qualify_candidates"])
                    or r["base_tests"]!=int(m["qualify_predicates"])+int(m["mask_qualify_rejects"])
                    or r["retained_cache"]!=int(m["qualify_predicates"])
                    or r["saved_tests"]>min(r["gone_owned"],int(m["mask_qualify_rejects"]))
                    or r["gone_incoming"]>int(m["incoming_decisions"])
                    or r["gone_owned"]>int(m["qualify_checks"])
                    or r["skipped_blocks"]*r["k"]!=r["skipped_copies"]+r["unused_tail"]
                    or r["skipped_copies"]<r["gone_owned"]+r["gone_incoming"]+r["partial_candidates"]
                    or r["remaining_tests"]!=r["base_tests"]-r["saved_tests"]+r["extra_tests"]
                    or r["net_words"]!=32*(r["saved_tests"]-r["extra_tests"])-r["block_words"]-r["build_words"]):
                raise ValueError("A7 accounting mismatch")
            if row["rule"] in ("or","lane") and (
                    r["tested"]+r["floor_skips"]!=r["eligible"] or r["eligible"]>r["blocks"]
                    or r["skipped_blocks"]>r["tested"] or r["extra_tests"]>r["guard_tests"]
                    or r["block_words"]>32*r["tested"]):
                raise ValueError("A7 block gate mismatch")
        ideal,safe,plain,lane,cut=group
        if (cut["gone_owned"] or cut["saved_tests"] or cut["extra_tests"] or
                cut["skipped_copies"]>cut["incoming_copies"] or
                cut["skipped_blocks"]>cut["tested"] or cut["tested"]!=cut["eligible"]):
            raise ValueError("cut removed a first decision")
        for col in ("skipped_blocks","skipped_copies","gone_owned","gone_incoming","saved_tests"):
            if not plain[col]<=lane[col]<=safe[col]<=ideal[col]:
                raise ValueError("A7 opportunity bounds reversed")


def build_probe(build,run):
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    jobs = int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a7",
             "bri_build_index","bri_build_core_index","bri_query_ordered_v3a5_1024",
             "bri_query_ordered_v3a7cut","verify_adaptive_fli"],run/"build.log")
    with tempfile.TemporaryDirectory(dir=run) as tmp:
        checked([build/"bin"/"verify_adaptive_fli",tmp],run/"verify.log")
    from run_server_ablation import fields
    report = fields(run/"verify.log")
    if (report.get("all_passed")!="1" or int(report.get("ordered_v3a7cut_cases",0))<4500
            or report.get("ordered_v3a7cut_spill_cases")!="2"):
        raise ValueError("incomplete pre-heap regression")
    env = dict(os.environ,A7_BIN_DIR=str(build/"bin"))
    env.pop("A7_LOCAL_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a7.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,
                       env=env)
    return build/"bin"/"diagnose_v3a7"


def analyze(probe,case,source,path,eps,limit):
    index = source["index"]/"base.bri"
    with tempfile.TemporaryDirectory(dir=case) as tmp:
        m = measured(case/"probe",[probe,index,path,eps,MU,tmp],limit)
        if m["status"]!=0:
            raise RuntimeError(f"probe exited with {m['status']}")
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise RuntimeError("BRI changed during diagnostic")
        actual = hashes(Path(tmp),eps)
        save_json(case/"hashes.json",actual)
        if actual!=source["reference"]:
            raise RuntimeError("cluster or role mismatch")
        data = []
        for filename in ("a7.tsv","strata.tsv"):
            with (Path(tmp)/filename).open(encoding="utf-8") as stream:
                data.append(list(csv.DictReader(stream,delimiter="\t")))
        validate(m,data[0])
        for r in data[0]:
            for key in ("qualify_candidates","incoming_decisions","qualify_checks","mask_qualify_rejects"):
                r[key]=m[key]
            by_k = [s for s in data[1] if s["k"]==r["k"]]
            if (sum(int(s["blocks"]) for s in by_k)!=int(r["blocks"])
                    or sum(int(s[r["rule"]]) for s in by_k)!=int(r["skipped_blocks"])):
                raise ValueError("stratum mismatch")
        query_data = [[dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU,**r) for r in group]
                      for group in data]
    timing = []
    for turn,labels in enumerate((PAIR,PAIR[::-1]),1):
        both = {}
        for position,label in enumerate(labels,1):
            exe = probe.with_name("bri_query_ordered_"+label+probe.suffix)
            prefix = case/f"{turn}-{label}"
            with tempfile.TemporaryDirectory(dir=case) as tmp:
                item = measured(prefix,[exe,index,path,eps,MU,tmp],limit)
                if item["status"]!=0:
                    raise RuntimeError(f"{label} failed in round {turn}")
                actual = hashes(Path(tmp),eps)
                save_json(case/(prefix.name+"-hashes.json"),actual)
                if actual!=source["reference"]:
                    raise RuntimeError(f"{label} hash mismatch")
                both[label] = item
                numbers = {k:(float if k.endswith("_ms") else int)(item[k]) for k in METRICS}
                if not all(math.isfinite(v) and v>=0 for v in numbers.values()) or not numbers["online_compute_ms"]:
                    raise ValueError("bad timing or work measurement")
                timing.append(dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU,
                                   round=turn,position=position,variant=label,**numbers))
        check_pair(both[PAIR[0]],both[PAIR[1]],m,data[0][0])
    if digest(index)!=source["index_hashes"]["base.bri"]:
        raise RuntimeError("BRI changed during paired queries")
    return query_data[0],query_data[1],timing


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root = Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build = Path(os.getenv("BUILD_DIR",ROOT/"build-linux-ordered-v3a7")).resolve()
    run = Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-ordered-v3a7-")))
    print("Results:",run,flush=True)
    rows,strata,timing,errors = [],[],[],[]
    try:
        source,sources = find_source(root,base_only=True)
        limit = int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("positive LIMIT_SECONDS required")
        print("Verified BRI source:",source,flush=True)
        provenance = {str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                      for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"] = digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a7_opportunity",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Block replay excluded from timings. "
                    "Separate A5-1024 and A7-Cut online runs in ABBA order. No block timing."))
        probe = build_probe(build,run)
        for name,(path,eps) in CASES.items():
            print(f"[{name}] A7 opportunities K=4,8,16",flush=True)
            case=run/name
            case.mkdir()
            try:
                cases,bands,times = analyze(probe,case,sources[name],path,eps,limit)
                rows.extend(cases)
                strata.extend(bands)
                timing.extend(times)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(rows)!=15*len(CASES) or len(timing)!=4*len(CASES):
            errors.append(f"Incomplete: {len(rows)} rows")
        write_table(run/"summary.tsv",rows)
        write_table(run/"strata.tsv",strata)
        write_table(run/"timing.tsv",timing)
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(rows)//15,validated_rows=len(rows),validated_runs=len(timing)))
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
