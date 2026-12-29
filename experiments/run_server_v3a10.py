#!/usr/bin/env python3
"""Fixed no_endpoint A5 execution and A10 structural diagnostics. No A10 timing."""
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

from run_server_majority import ROOT,MU,checked,digest,hashes,measured,save_json,write_table
from run_server_majority_diagnosis import CASES,find_source

MODES=("fixed","degree","collision","split")
BANDS=("1-16","17-64","65-256","257+")
COMPARE=("qualify_checks","qualify_predicates","mask_qualify_rejects","qualify_prefix_checks",
         "qualify_prefix_reads","qualify_full_checks","exact_similarity_checks","witness_entries_read",
         "adaptive_streaming_checks","adaptive_streaming_entries","target_vertices")


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    if arm=="control":
        return [exe(bins,"bri_query_ordered_a5_components"),index,path,eps,MU,out,"no_endpoint"]
    cmd=[exe(bins,"diagnose_v3a10"),index,path,eps,MU,out]
    return cmd+["--zero-cache"] if arm=="zero" else cmd


def read_tables(folder):
    results=[]
    for name in ("runs","gaps"):
        with (Path(folder)/(name+".tsv")).open(encoding="utf-8") as stream:
            results.append(list(csv.DictReader(stream,delimiter="\t")))
    return results


def validate(base,audit,records,gaps):
    zero=base is None
    if (audit.get("algorithm")!="a10_selection" or audit.get("all_passed")!="1"
            or audit.get("cache_budget_mib")!=("0" if zero else "32")):
        raise ValueError("invalid diagnostic")
    if not zero:
        if (base.get("algorithm")!="ordered_a5_components" or base["component_arm"]!="no_endpoint"
                or base["cache_budget_mib"]!="32" or base["mu"]!="5" or base["endpoint_accepts"]!="0"
                or base["target_vertices"]!=base["mask_rows1024"]):
            raise ValueError("incorrect baseline")
        for key in COMPARE:
            if base[key]!=audit[key]:
                raise ValueError("unexpected baseline difference: "+key)
    if [r["mode"] for r in records]!=list(MODES):
        raise ValueError("missing or duplicate arms")
    if [(r["answer"],r["band"]) for r in gaps]!=[(a,b) for a in ("0","1") for b in BANDS]:
        raise ValueError("invalid gap matrix")
    for r in gaps:
        if any(int(r[k])<0 for k in ("requests","prefix_reads","stream_entries","full")) or int(r["full"])>int(r["requests"]):
            raise ValueError("invalid gap totals")
    def total(key,answer=None,limit=4):
        return sum(int(r[key]) for r in gaps if r["band"] in BANDS[:limit]
                   and (answer is None or int(r["answer"])==answer))
    n=int(audit["target_vertices"])
    cap=min(64,n//4)
    data={}
    for raw in records:
        mode=raw["mode"]
        r=data[mode]={k:(float(v) if k.endswith("_ms") else int(v))
                      for k,v in raw.items() if k!="mode"}
        if any(not math.isfinite(v) or v<0 for v in r.values()):
            raise ValueError("invalid counters")
        if (r["requests"]!=total("requests") or r["positive"]!=total("requests",1)
                or r["remaining"]+r["accepted"]+r["rejected"]!=r["requests"]
                or r["prefix_calls"]>r["remaining"] or r["streams"]>r["full"]
                or r["full"]>r["remaining"] or r["all_prefix"]<r["prefix_reads"]
                or r["all_stream"]<r["stream_entries"]):
            raise ValueError("inconsistent requests: "+mode)
        if mode=="fixed":
            for k,metric in (("requests","qualify_predicates"),("prefix_reads","qualify_prefix_reads"),
                             ("prefix_calls","qualify_prefix_checks"),("full","qualify_full_checks"),
                             ("all_prefix","witness_entries_read"),("all_stream","adaptive_streaming_entries")):
                if r[k]!=int(audit[metric]):
                    raise ValueError("baseline counter mismatch: "+k)
            if any(r[k]!=total(k) for k in ("prefix_reads","stream_entries","full")):
                raise ValueError("gap totals mismatch")
            if any(r[k] for k in ("accepted","rejected","selected","credited_prefix","credited_stream","refined_bytes")):
                raise ValueError("invalid fixed arm")
        else:
            if (r["selected"]>cap or (mode!="split" and r["selected"]!=cap)
                    or (mode=="split" and r["accepted"])
                    or r["build_entries"]!=int(audit["incidences"])
                    or r["build_or_words"]!=17*r["build_entries"]
                    or r["refined_bytes"]<138*n):
                raise ValueError("invalid layout: "+mode)
            if (r["accepted"]>total("requests",1,2) or r["rejected"]>total("requests",0,2)
                    or r["credited_prefix"]>total("prefix_reads",limit=2)
                    or r["credited_stream"]>total("stream_entries",limit=2)):
                raise ValueError("budget bound violated: "+mode)
    return data


def summarize(records,gaps):
    fixed=records[0]
    for r in records:
        for k in ("prefix_reads","stream_entries","full","all_prefix","all_stream","all_generated"):
            r["saved_"+k]=int(fixed[k])-int(r[k])
    for answer in ("0","1"):
        totals=dict.fromkeys(("requests","prefix_reads","stream_entries","full"),0)
        for row in gaps:
            if row["answer"]==answer:
                for key in totals:
                    totals[key]+=int(row[key])
                    row["cumulative_"+key]=totals[key]


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a10",
             "bri_build_index","bri_build_core_index","bri_query_ordered_a5_components"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A10_BIN_DIR=str(bins))
    env.pop("A10_CPP_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a10.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
    return bins


def analyze(bins,case,source,path,eps,limit):
    index=source["index"]/"base.bri"
    logs={}
    records=[]
    try:
        for arm in ("control","audit"):
            print(f"[{case.name}] {arm}",flush=True)
            with tempfile.TemporaryDirectory(dir=case) as tmp:
                m=measured(case/arm,command(bins,arm,index,path,eps,tmp),limit)
                if m["status"]!=0:
                    raise RuntimeError(f"{arm} exited with status {m['status']}")
                logs[arm]=m
                actual=hashes(Path(tmp),eps)
                save_json(case/(arm+"-hashes.json"),actual)
                if actual!=source["reference"]:
                    raise ValueError(f"{arm}: cluster or role mismatch")
                if arm=="audit":
                    records,gaps=read_tables(tmp)
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed")
    audit=logs["audit"]
    validate(logs["control"],audit,records,gaps)
    summarize(records,gaps)
    labels=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU)
    trace=dict(labels,**{k:int(audit[k]) for k in audit if k in COMPARE or k in ("base_mask_bytes","incidences","trace_bytes")})
    trace["audit_rss_kb"]=int(audit["max_rss_kb"])
    trace["control_rss_kb"]=int(logs["control"]["max_rss_kb"])
    return trace,[dict(labels,**r) for r in records],[dict(labels,**r) for r in gaps]


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a10-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a10-audit-")))
    print("Results:",run,flush=True)
    trace,groups,bands,errors=[],[],[],[]
    try:
        source,sources=find_source(root,base_only=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("positive LIMIT_SECONDS required")
        print("Verified BRI source:",source,flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a10_audit",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Independent no_endpoint scans. Gap counts are per-pair ceilings, not a shared selection or timing."))
        bins=build_probe(build,run)
        for name,(path,eps) in CASES.items():
            case=run/name
            case.mkdir()
            try:
                t,records,dist=analyze(bins,case,sources[name],path,eps,limit)
                trace.append(t)
                groups.extend(records)
                bands.extend(dist)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"trace.tsv",trace)
            write_table(run/"runs.tsv",groups)
            write_table(run/"gaps.tsv",bands)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(trace)!=len(CASES) or len(groups)!=len(CASES)*len(MODES) or len(bands)!=len(CASES)*2*len(BANDS):
            errors.append(f"Incomplete: {len(trace)} validated datasets")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(trace),validated_rows=len(groups),gap_rows=len(bands)))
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
