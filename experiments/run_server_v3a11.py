#!/usr/bin/env python3
"""Fixed no_endpoint A5 execution and A11 structural diagnostics. No A11 timing."""
import csv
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

MODES=("fixed","noncore","all","lazy","pending")
STAGES=("qualify","connect","border","absent")
CELLS=[(a,b) for a in STAGES for b in STAGES if (a,b)!=("absent","absent")]
COMPARE=("qualify_checks","qualify_predicates","mask_qualify_rejects","qualify_prefix_checks",
         "qualify_prefix_reads","qualify_full_checks","exact_similarity_checks","witness_entries_read",
         "adaptive_streaming_checks","adaptive_streaming_entries","target_vertices")


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    if arm=="control":
        return [exe(bins,"bri_query_ordered_a5_components"),index,path,eps,MU,out,"no_endpoint"]
    cmd=[exe(bins,"diagnose_v3a11"),index,path,eps,MU,out]
    return cmd+["--zero-cache"] if arm=="zero" else cmd


def read_tables(folder):
    results=[]
    for name in ("runs","flow"):
        with (Path(folder)/(name+".tsv")).open(encoding="utf-8") as stream:
            results.append(list(csv.DictReader(stream,delimiter="\t")))
    return results


def validate(base,audit,records,flow):
    zero=base is None
    if (audit.get("algorithm")!="a11_deferred" or audit.get("all_passed")!="1"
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
    if [(r["mode"],r["old_stage"],r["new_stage"]) for r in flow]!=[
            (mode,x,y) for mode in MODES for x,y in CELLS]:
        raise ValueError("invalid phase matrix")
    data={}
    for raw in records:
        mode=raw["mode"]
        r=data[mode]={k:int(v) for k,v in raw.items() if k!="mode"}
        if (any(v<0 for v in r.values()) or r["peak_slots"]>3
                or r["queued"]!=r["released"]+r["discard_nn"]+r["retained"]
                or r["retained"]!=r["transferred"]+r["late_nn"]+r["same_label"]+r["late_check"]
                or not r["left_rows"]<=r["retained"]<=3*r["left_rows"]
                or max(r["late_backend"],r["late_yes"])>r["late_check"]
                or r["qualify_candidates"]!=r["qualify_checks"]+r["incoming"]
                or r["prefix_calls"]>r["requests"] or not r["streams"]<=r["full"]<=r["requests"]<=r["all_requests"]
                or r["full"]>r["all_full"] or r["all_full"]>r["all_requests"]
                or r["q_generated"]>r["all_generated"] or r["q_activations"]>r["all_activations"]):
            raise ValueError("invalid deferred counters: "+mode)
        if mode=="fixed":
            for k,metric in (("requests","qualify_predicates"),("prefix_reads","qualify_prefix_reads"),
                             ("prefix_calls","qualify_prefix_checks"),("full","qualify_full_checks"),
                             ("all_prefix","witness_entries_read"),("all_stream","adaptive_streaming_entries"),
                             ("qualify_checks","qualify_checks"),("all_requests","exact_similarity_checks")):
                if r[k]!=int(audit[metric]):
                    raise ValueError("baseline counter mismatch: "+k)
            if r["queued"] or r["exception_bytes"]:
                raise ValueError("control deferred work")
        elif r["exception_bytes"]!=12*int(audit["target_vertices"]) or (mode=="noncore" and r["retained"]):
            raise ValueError("invalid exception table")
        parts=[x for x in flow if x["mode"]==mode]
        for x in parts:
            if (any(int(x[k])<0 for k in ("pairs","positive","old_prefix","new_prefix","old_stream","new_stream"))
                    or int(x["positive"])>int(x["pairs"])
                    or (mode=="fixed" and x["old_stage"]!=x["new_stage"] and int(x["pairs"]))):
                raise ValueError("invalid pair flow")
        for side,ref in (("old",data["fixed"]),("new",r)):
            def count(field,stage=None):
                return sum(int(x[field]) for x in parts if
                           (x[side+"_stage"]!="absent" if stage is None else x[side+"_stage"]==stage))
            for key,all_key,q_key in (("pairs","all_requests","requests"),
                                      (side+"_prefix","all_prefix","prefix_reads"),
                                      (side+"_stream","all_stream","stream_entries")):
                if (count(key)!=ref[all_key] or count(key,"qualify")!=ref[q_key]
                        or (key!="pairs" and count(key,"absent"))):
                    raise ValueError("pair flow mismatch: "+side+key)
    for key in ("queued","released","discard_nn","retained","transferred","late_nn",
                "same_label","late_check","late_yes","requests","all_requests"):
        if data["lazy"][key]!=data["all"][key]:
            raise ValueError("activation changed decisions: "+key)
    return data


def summarize(records,flow):
    fixed=records[0]
    for r in records:
        for k in ("requests","prefix_reads","stream_entries","full","all_requests","all_prefix",
                  "all_stream","all_generated","all_activations","all_full","all_intersection_units"):
            r["saved_"+k]=int(fixed[k])-int(r[k])
        parts=[x for x in flow if x["mode"]==r["mode"]]
        for status,side in (("removed","new"),("added","old")):
            r[status+"_pairs"]=sum(int(x["pairs"]) for x in parts if x[side+"_stage"]=="absent")
        if r["removed_pairs"]-r["added_pairs"]!=r["saved_all_requests"]:
            raise ValueError("unbalanced request delta")


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a11",
             "bri_build_index","bri_build_core_index","bri_query_ordered_a5_components"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A11_BIN_DIR=str(bins))
    env.pop("A11_CPP_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a11.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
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
                    records,flow=read_tables(tmp)
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed")
    audit=logs["audit"]
    validate(logs["control"],audit,records,flow)
    summarize(records,flow)
    labels=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU)
    trace=dict(labels,**{k:int(audit[k]) for k in audit if k in COMPARE or k in ("base_mask_bytes","incidences","trace_bytes")})
    trace["audit_rss_kb"]=int(audit["max_rss_kb"])
    trace["control_rss_kb"]=int(logs["control"]["max_rss_kb"])
    return trace,[dict(labels,**r) for r in records],[dict(labels,**r) for r in flow]


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a11-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a11-audit-")))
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
        save_json(run/"environment.json",dict(version="a11_audit",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Independent no_endpoint scans. Flow counts unordered pairs reaching the backend, not candidate counts."))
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
            write_table(run/"flow.tsv",bands)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(trace)!=len(CASES) or len(groups)!=len(CASES)*len(MODES) or len(bands)!=len(CASES)*len(MODES)*len(CELLS):
            errors.append(f"Incomplete: {len(trace)} validated datasets")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(trace),validated_rows=len(groups),flow_rows=len(bands)))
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
