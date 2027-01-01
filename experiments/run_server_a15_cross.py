#!/usr/bin/env python3
"""Replay grouped64 against A15 decisions using the same BRI and M=5 as A14."""
import csv
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_a15_groups import (ROOT,checked,digest,exe,measured,read_json,
                                    save_json,source_run,write_table)
from run_server_ablation import fields

STAGES=("inside","zero","positive")
WORK=("local_pairs","external_pairs","probes","right_builds","right_items")
PREP=("groups","inside","cross","support","fringe_checks","fringe_hits",
      "inside_or","zero_or","dense_or","dense_add","mask_bytes",
      "pivot_tests","bridge_tests","fringe_centers","fringe_star_tests")


def compile_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("invalid BUILD_JOBS")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release","-DCMAKE_CXX_COMPILER=g++",
             "-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_a15_cross","a13",
             "bri_build_index"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A15_CROSS_BIN=str(bins))
    env.pop("A15_CROSS_CSV",None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a15_cross.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    return bins


def find_bri(source,name,expected):
    # A14 may have used a raw input, a custom config or the majority_v1 tree.
    original=Path(read_json(source/"environment.json")["source"])
    candidates=[source/name/"base.bri",original/name/"index"/"base.bri"]
    if original.is_file() and original.suffix.lower()==".json":
        item=read_json(original).get(name,{})
        if "index" in item:
            candidates.append(ROOT/item["index"])
    if os.getenv("SOURCE_RUN"):
        candidates.insert(0,Path(os.environ["SOURCE_RUN"])/name/"index"/"base.bri")
    if os.getenv("A15_BRI"):
        candidates.insert(0,Path(os.environ["A15_BRI"]))
    for p in dict.fromkeys(candidates):
        if p.is_file() and digest(p)==expected:
            return p.resolve()
    raise ValueError("missing matching BRI for "+name+" (use SOURCE_RUN or A15_DATASET and A15_BRI)")


def validate(name,report,rec):
    with report.open(encoding="utf8",newline="") as f:
        rows=list(csv.DictReader(f,delimiter="\t"))
    expected=[("base","baseline")]+[(size,step) for size in ("large","all") for step in STAGES]
    if [(r["scope"],r["stage"]) for r in rows]!=expected:
        raise ValueError("incomplete work report")
    m=int(rec["class_pairs"])
    base={k:int(rec[k]) for k in WORK}
    contain=int(rec["containment"])
    if m!=base["local_pairs"]+base["external_pairs"]+contain:
        raise ValueError("invalid baseline partition")
    records=[]
    for raw in rows:
        scope,stage=raw["scope"],raw["stage"]
        r={k:int(v) for k,v in raw.items() if k not in ("scope","stage")}
        sources=() if scope=="base" else ("large",) if scope=="large" else ("large","small")
        covered=sum(int(rec[p+"_inside"])+(int(rec[p+"_cross"]) if stage!="inside" else 0)
                    for p in sources)
        if (min(r.values())<0 or r["covered"]!=covered or not r["omitted"]<=r["resolved"]<=covered<=m
            or r["submissions"]!=m-r["omitted"] or r["contained_overlap"]>min(contain,r["resolved"])
            or r["resolved"]-r["contained_overlap"]!=m-contain-r["local_pairs"]-r["external_pairs"]
            or r["right_builds"]>r["external_pairs"] or r["right_items"]<r["right_builds"]
            or r["partial_builds"]>r["right_builds"] or r["partial_items"]>r["right_items"]
            or r["partial_builds"]+base["right_builds"]-r["right_builds"]>base["external_pairs"]-r["external_pairs"]):
            raise ValueError("work partition mismatch")
        if scope=="base" and any(r[k]!=base[k] for k in WORK):
            raise ValueError("wrong baseline")
        for prev in records:
            if prev["scope"] in ("base",scope) or (prev["stage"]==stage and scope=="all"):
                if (any(r[k]>prev[k] for k in WORK) or
                    any(r[k]<prev[k] for k in ("omitted","resolved","contained_overlap"))):
                    raise ValueError("non-monotone savings")
        if stage=="positive" and r["omitted"]!=records[-1]["omitted"]:
            raise ValueError("positive correction cannot omit an edge")
        r["class_pairs"]=m
        r["saved_intersections"]=r["resolved"]-r["contained_overlap"]
        for key in WORK:
            r["saved_"+key]=base[key]-r[key]
            r["saved_"+key+"_pct"]=100*(base[key]-r[key])/base[key] if base[key] else 0
        records.append(dict(dataset=name,path=rec["path"],scope=scope,stage=stage,**r))
    return records


def analyze(case,bins,source,manifest,limit):
    name=case.name
    cert=source/name/"m5.a13"
    prior=fields(source/name/"m5.log")
    info=read_json(source/name/"input.json")
    bri=find_bri(source,name,info["bri"])
    if digest(cert)!=manifest["sha256"] or info["path"]!=manifest["path"]:
        raise ValueError("A14 certificate or path mismatch")
    save_json(case/"source.json",dict(m5=manifest,bri=info["bri"],path=str(bri)))
    report=case/"work.tsv"
    rec=measured(case/"audit",[exe(bins,"diagnose_a15_cross"),bri,manifest["path"],cert,report],limit)
    if rec["status"] or rec.get("algorithm")!="a15_cross":
        raise RuntimeError("diagnosis failed, see audit.log")
    if (prior["build_order"]!="grouped" or prior["block_width"]!="64" or prior["layout"]!="owner"
        or any(str(rec[k])!=manifest[k] for k in ("path","vertices","classes","class_pairs",
                                                 "common_sum","probes","stored_edges"))
        or any(str(rec[k])!=prior[k] for k in (*WORK,"containment"))):
        raise ValueError("grouped64 baseline differs from original A14 run")
    result=validate(name,report,rec)
    details=[dict(dataset=name,group_size=size,**{k:int(rec[size+"_"+k]) for k in PREP})
             for size in ("large","small")]
    if digest(cert)!=manifest["sha256"] or digest(bri)!=info["bri"]:
        raise ValueError("input changed")
    return result,details


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a15-cross")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+"a15-cross-"))
    print("Results:",run,flush=True)
    cases={}
    records,details,errors=[],[],[]
    try:
        source,cases=source_run(root)
        print("A14 source:",source,flush=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("invalid timeout")
        provenance={str(p.relative_to(ROOT)):digest(p) for folder in ("src","experiments")
                    for p in (ROOT/folder).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a15_cross",cases=list(cases),source=str(source),
                  source_sha256=provenance,scope="one full reference pass, inferred work, no timing speedups"))
        bins=compile_probe(build,run)
        for name,manifest in cases.items():
            case=run/name
            case.mkdir()
            print(f"[{name}] replay grouped64",flush=True)
            try:
                rows,prep=analyze(case,bins,source,manifest,limit)
                records.extend(rows)
                details.extend(prep)
                for r in rows[1:]:
                    print(f"  {r['scope']} {r['stage']} saved probes {r['saved_probes_pct']:.2f}% "
                          f"right builds {r['saved_right_builds_pct']:.2f}% "
                          f"right items {r['saved_right_items_pct']:.2f}%",flush=True)
            except Exception as err:
                errors.append(f"{name}: {err}")
            write_table(run/"summary.tsv",records)
            write_table(run/"preparation.tsv",details)
    except Exception as err:
        errors.append(str(err))
    finally:
        if not cases or len(records)!=7*len(cases) or len(details)!=2*len(cases):
            errors.append("incomplete work matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(records)//7,summary_rows=len(records),prep_rows=len(details)))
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
