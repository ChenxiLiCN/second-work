#!/usr/bin/env python3
"""Fixed no_endpoint A5 execution and A8 structural diagnostics. No A8 timing."""
import csv
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_ablation import fields
from run_server_majority import ROOT,MU,checked,digest,hashes,measured,save_json,write_table
from run_server_majority_diagnosis import CASES,find_source

SCOPES=("all","eligible","linear","packed","exact_cost","proof","one_pass","opportunity")
NAMES=("scope","size_band","load_band","pending_band")
WORK=("pairs","positive","mask","cache","prefix","stream","full","units",
      "beyond","beyond_prefix","beyond_stream")
TRACE=tuple(prefix+"_"+key for prefix in ("q","cross","floor","local") for key in WORK)
COMPARE=("qualify_checks","qualify_predicates","mask_qualify_rejects","qualify_prefix_reads",
         "qualify_full_checks","exact_similarity_checks","witness_entries_read","target_vertices")


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    if arm=="control":
        return [exe(bins,"bri_query_ordered_a5_components"),index,path,eps,MU,out,"no_endpoint"]
    return [exe(bins,"diagnose_v3a8"),index,path,eps,MU,out]


def validate(base,probe,records):
    if (base.get("algorithm")!="ordered_a5_components" or base.get("component_arm")!="no_endpoint"
            or base["cache_budget_mib"]!="32" or base["mu"]!="5"
            or base["target_vertices"]!=base["mask_rows1024"] or base["endpoint_accepts"]!="0"
            or probe.get("algorithm")!="a8_opportunity" or probe.get("all_passed")!="1"):
        raise ValueError("wrong probe settings or incomplete run")
    for key in COMPARE:
        if base[key]!=probe[key]:
            raise ValueError("baseline counter mismatch: "+key)
    for key in TRACE:
        if int(probe[key])<0:
            raise ValueError("invalid trace counter")
    groups={r["scope"]:r for r in records if r["scope"]!="band"}
    bands=[r for r in records if r["scope"]=="band"]
    if set(groups)!=set(SCOPES) or len(records)!=len(bands)+len(SCOPES):
        raise ValueError("missing or duplicate scope")
    if len(set(tuple(r[k] for k in NAMES) for r in bands))!=len(bands):
        raise ValueError("duplicate stratum")
    for key,value in groups["all"].items():
        if key not in NAMES and sum(int(r[key]) for r in bands)!=int(value):
            raise ValueError("strata do not add up: "+key)
    for r in records:
        x={k:int(v) for k,v in r.items() if k not in NAMES}
        if (min(x.values())<0 or not x["union_read"]<=x["packed_read"]<=x["external_read"]
                or x["one_core"]+x["one_noncore"]>x["pending"] or x["isolated_in_positive"]
                or x["isolated"]>x["vertices"] or x["common_core"]>x["one_core"]
                or x["support"]>x["external_read"] or x["common_size"]>x["common_read"]
                or x["cheap_core"]+x["cheap_noncore"]>x["pending"]
                or x["common_core"]>x["cheap_core"] or x["pending"]>x["vertices"]
                or x["active_sources"]>x["pending"] or x["in_mask"]>x["pre_mask_limit"]):
            raise ValueError("invalid A8 structural counter")
        for key in WORK:
            if (x["in_"+key]+x["out_"+key]>int(probe["q_"+key])
                    or x["seed_out_"+key]>x["out_"+key] or x["one_out_"+key]>x["out_"+key]
                    or x["isolated_in_"+key]>x["in_"+key]):
                raise ValueError("double counted baseline work: "+key)
        for key in ("in","out","seed_out"):
            if not x[key+"_full"]<=x[key+"_cache"]<=x[key+"_mask"]<=x[key+"_pairs"]:
                raise ValueError("inconsistent cache path")
    for k in WORK:
        if int(groups["all"]["in_"+k])+int(probe["cross_"+k])!=int(probe["q_"+k]):
            raise ValueError("internal/cross trace mismatch")
    for k in ("floor","local"):
        if int(probe[k+"_positive"])!=int(probe[k+"_cache"]):
            raise ValueError("invalid density proof")
    if not int(probe["floor_cache"])<=int(probe["local_cache"])<=int(probe["q_cache"]):
        raise ValueError("component domain violated containment")
    for suffix,counter in (("","cache"),("_prefix","prefix"),("_stream","stream")):
        if int(probe["q_beyond"+suffix])+int(probe["local_"+counter])!=int(probe["q_"+counter]):
            raise ValueError("overlap correction mismatch")
    return groups


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a8",
             "bri_build_index","bri_build_core_index","bri_query_ordered_a5_components"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A8_BIN_DIR=str(bins))
    env.pop("A8_LOCAL_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a8.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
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
                    with (Path(tmp)/"groups.tsv").open(encoding="utf-8") as stream:
                        records=list(csv.DictReader(stream,delimiter="\t"))
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed")
    audit=logs["audit"]
    validate(logs["control"],audit,records)
    labels=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU)
    trace=dict(labels,**{k:int(audit[k]) for k in TRACE+COMPARE})
    trace["audit_rss_kb"]=int(audit["max_rss_kb"])
    trace["control_rss_kb"]=int(logs["control"]["max_rss_kb"])
    return trace,[dict(labels,**r) for r in records]


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a8-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a8-audit-")))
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
        save_json(run/"environment.json",dict(version="a8_audit",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Qualification opportunity on no_endpoint. No A8 speedup."))
        bins=build_probe(build,run)
        for name,(path,eps) in CASES.items():
            case=run/name
            case.mkdir()
            try:
                t,records=analyze(bins,case,sources[name],path,eps,limit)
                trace.append(t)
                groups.extend(r for r in records if r["scope"]!="band")
                bands.extend(r for r in records if r["scope"]=="band")
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"trace.tsv",trace)
            write_table(run/"groups.tsv",groups)
            write_table(run/"bands.tsv",bands)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(trace)!=len(CASES) or len(groups)!=len(CASES)*len(SCOPES):
            errors.append(f"Incomplete: {len(trace)} validated datasets")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(trace),validated_rows=len(groups)))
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
