#!/usr/bin/env python3
"""A13 offline factor-layout audit. No similarity forest or query timing."""
import csv
import math
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_majority import ROOT, checked, digest, measured, save_json, write_table
from run_server_majority_diagnosis import CASES, find_source
from run_server_v3a12 import exe, load_cases

MODES=("raw","id","owner","hybrid")
BANDS=("0","1","2-4","5-16","17-64","65-256","257+")
TIMERS=("left_ms","right_ms","intersection_ms","batch_ms")
COUNTS=("pairs","containment","common_sum","right_builds","raw_reads","chunk_reads","input_bytes","probes")


def read(path):
    with path.open(encoding="utf8") as stream:
        return list(csv.DictReader(stream,delimiter="\t"))


def numeric(row):
    return {k:(float(v) if k.endswith("_ms") else int(v)) for k,v in row.items()}


def command(bins,index,path,mode,blocks,repeats,out):
    return [exe(bins,"diagnose_v3a13"),index,path,mode,blocks,repeats,out]


def collect(folder,log,mode,blocks,repeats):
    folder=Path(folder)
    if int(log["status"]) or log.get("all_passed")!="1" or log["mode"]!=mode:
        raise ValueError("failed A13 process: "+mode)
    v=numeric({k:x for k,x in log.items() if k not in ("mode","status","elapsed_s","all_passed")})
    if any(not math.isfinite(x) or x<0 for x in v.values()):
        raise ValueError("invalid measurement")
    raw=v["raw_items"]
    tiled=v["chunks"]
    g=v["classes"]
    sidecar=folder/"coordinates.bin"
    if (v["payload_bytes"]!=raw*4+tiled*12 or
        v["compact_bytes"]!=(folder/"factors.bin").stat().st_size or
        v["coordinate_bytes"]!=(sidecar.stat().st_size if sidecar.exists() else 0) or
        v["view_bytes"]!=v["compact_bytes"]+v["coordinate_bytes"] or
        v["view_bytes"]<v["payload_bytes"] or
        v["raw_tables"]+v["packed_tables"]!=v["nonempty"] or
        v["class_incidences"]>v["incidences"] or g>v["vertices"] or
        v["row_members"]!=g+2*v["class_edges"] or v["row_items"]>v["row_members"] or
        v["class_edges"]>min(v["projected_edges"],v["pair_deliveries"]) or
        v["total_blocks"]!=(g+31)//32 or
        v["sampled_blocks"]!=min(blocks or v["total_blocks"],v["total_blocks"])):
        raise ValueError("inconsistent structure: "+mode)
    if mode=="raw" and (tiled or raw!=v["class_incidences"] or v["tiles"] or
                        v["row_items"]!=v["row_members"]):
        raise ValueError("invalid raw representation")
    if mode in ("id","owner") and (raw or v["raw_tables"]):
        raise ValueError("raw entries in all-tiled representation")
    dist=read(folder/"distribution.tsv")
    if [r["band"] for r in dist]!=list(BANDS):
        raise ValueError("invalid distribution")
    for k,other in (("rows","classes"),("classes","classes"),("vertices","vertices"),
                    ("tables","centers"),("class_incidences","class_incidences"),
                    ("packed_tables","packed_tables"),("payload_bytes","payload_bytes")):
        if sum(int(r[k]) for r in dist)!=v[other]:
            raise ValueError("distribution mismatch: "+k)
    times=[numeric(r) for r in read(folder/"rounds.tsv")]
    if [r["round"] for r in times]!=list(range(1,repeats+1)):
        raise ValueError("incomplete rounds")
    for row in times:
        if (any(x<0 or not math.isfinite(x) for x in row.values()) or
            any(row[k]!=times[0][k] for k in COUNTS) or
            row["input_bytes"]!=4*row["raw_reads"]+12*row["chunk_reads"] or
            row["pairs"]>v["class_edges"] or row["containment"]>row["pairs"] or
            row["common_sum"]<2*row["pairs"] or
            (v["sampled_blocks"]==v["total_blocks"] and row["pairs"]!=v["class_edges"])):
            raise ValueError("inconsistent sampled scores")
    v.update({k:times[0][k] for k in COUNTS})
    v.update({k:median(r[k] for r in times) for k in TIMERS})
    return v,times,dist


def compare(data):
    if set(data)!=set(MODES):
        raise ValueError("missing layout")
    base=data["raw"]
    for mode,v in data.items():
        for k in ("vertices","centers","incidences","projected_edges","classes","class_incidences",
                  "pair_deliveries","class_edges","row_members","total_blocks","sampled_blocks",
                  "pairs","containment","common_sum","right_builds","roundtrip","nonempty"):
            if v[k]!=base[k]:
                raise ValueError(mode+" did not use the same input/sample: "+k)
        if v["probes"]>base["probes"]:
            raise ValueError("packed row exceeds original cardinality")
    for k in ("row_items","probes","tiles"):
        if data["owner"][k]!=data["hybrid"][k]:
            raise ValueError("hybrid changed layout: "+k)
    for k in ("input_bytes","payload_bytes","degree_input_bytes","compact_bytes"):
        if data["hybrid"][k]>min(base[k],data["owner"][k]):
            raise ValueError("hybrid exceeds an alternative: "+k)


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a13",
             "bri_build_index","bri_build_core_index"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A13_BIN_DIR=str(bins))
    for key in ("A13_CPP_CSV","A13_CASES"):
        env.pop(key,None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a13.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
    return bins

def analyze(bins,case,source,path,limit,blocks,repeats,rotation):
    if "raw" in source:
        index=case/"base.bri"
        if measured(case/"index",[exe(bins,"bri_build_index"),source["raw"],index],limit)["status"]:
            raise RuntimeError("BRI build failed")
    else:
        index=source["index"]/"base.bri" if source["reference"] is not None else source["index"]
    sha=digest(index)
    if source["reference"] is not None and sha!=source["index_hashes"]["base.bri"]:
        raise ValueError("historical BRI changed")
    order=MODES[rotation:]+MODES[:rotation]
    save_json(case/"input.json",dict(bri=sha,size=index.stat().st_size,path=path,order=order))
    data={}
    rounds=[]
    distribution=[]
    try:
        for pos,mode in enumerate(order,1):
            print(f"[{case.name}] {mode}",flush=True)
            with tempfile.TemporaryDirectory(dir=case) as tmp:
                cmd=command(bins,index,path,mode,blocks,repeats,tmp)
                log=measured(case/mode,cmd,limit)
                if log["status"]:
                    raise RuntimeError(f"{mode} exited with status {log['status']}")
                values,times,dist=collect(tmp,log,mode,blocks,repeats)
                labels=dict(dataset=case.name,path=path,mode=mode,position=pos)
                data[mode]=dict(labels,**values)
                rounds.extend(dict(labels,**r) for r in times)
                distribution.extend(dict(labels,**r) for r in dist)
                # Preserve earlier successful layouts if the next process fails.
                write_table(case/"partial.tsv",list(data.values()))
                write_table(case/"rounds.tsv",rounds)
                write_table(case/"distribution.tsv",distribution)
    finally:
        if digest(index)!=sha:
            raise ValueError("BRI changed during diagnostic")
    compare(data)
    return [data[k] for k in MODES],rounds,distribution


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run real data on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a13-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a13-audit-")))
    print("Results:",run,flush=True)
    cases={}
    summary,rounds,dist,errors=[],[],[],[]
    repeats=0
    try:
        custom=os.getenv("A13_CASES")
        if custom:
            cases,sources=load_cases(custom)
            source=Path(custom).resolve()
        else:
            cases=CASES
            source,sources=find_source(root,base_only=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        blocks=int(os.getenv("A13_BLOCKS","128"))
        repeats=int(os.getenv("A13_REPEATS","3"))
        if limit<1 or not 0<=blocks<2**32 or not 1<=repeats<=100:
            raise ValueError("invalid timeout, block count or repeats")
        print("Case source:",source,flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a13_audit",
                  paths={name:p for name,(p,_) in cases.items()},blocks=blocks,width=32,repeats=repeats,
                  source_run=str(source),source_sha256=provenance,
                  scope="Factor view and matched source blocks only. No final forest or online query."))
        bins=build_probe(build,run)
        for i,(name,(path,_)) in enumerate(cases.items()):
            case=run/name
            case.mkdir()
            try:
                v,r,d=analyze(bins,case,sources[name],path,limit,blocks,repeats,i%len(MODES))
                summary.extend(v)
                rounds.extend(r)
                dist.extend(d)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"summary.tsv",summary)
            write_table(run/"rounds.tsv",rounds)
            write_table(run/"distribution.tsv",dist)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        expected=len(cases)*len(MODES)
        if not expected or len(summary)!=expected or len(rounds)!=expected*repeats or len(dist)!=expected*len(BANDS):
            errors.append("Incomplete layout matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(summary)//len(MODES),layouts=len(summary),
                  rounds=len(rounds),distribution_rows=len(dist)))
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
