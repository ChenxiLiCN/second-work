#!/usr/bin/env python3
"""A13 matched full builds. No sampling, new projection or pSCAN rerun."""
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_a13_full import (ROOT,CASES,find_source,load_cases,exe,run_checked,valid_build,
                                verified_time,run_query,save_json,checked,digest,write_table)

ARMS=(("original",32),("grouped",32),("original",64),("original",256),("auto",256))
INVARIANTS=("vertices","classes","projected_edges","class_pairs","containment","common_sum",
            "probes","protected_edges","residual","forest","stored_edges","index_bytes","certificate_sha256")
COUNTS=INVARIANTS[:-1]+("selected_order","block_width","right_builds","right_items",
                        "local_pairs","external_pairs","scratch_bytes","max_rss_kb")
TIMES=("compute_ms","build_total_ms","plan_ms","left_ms","contains_ms","right_ms",
       "intersection_ms","top_ms","forest_ms","score_and_top_ms")


def compile_order(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("invalid job count")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release","-DCMAKE_CXX_COMPILER=g++",
             "-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","a13","bri_build_index",
             "bri_build_core_index","bri_query_ordered_a5_components","bri_query_ordered_v3a5_1024"],
            run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A13_ORDER_BIN=str(bins),A13_FULL_BIN=str(bins))
    for key in ("A13_ORDER_CSV","A13_FULL_CSV","A13_CASES","A13_DATASET"):
        env.pop(key,None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        for test in ("test_a13_full.py","test_a13_order.py"):
            subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                            "-p",test,"-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
    return bins


def prior_digest(root,name,path,sha):
    for run in sorted(root.glob("*-a13-full-*"),reverse=True):
        if not run.is_dir():
            continue
        try:
            info=json.loads((run/name/"index.json").read_text(encoding="utf8"))
            status=json.loads((run/"status.json").read_text(encoding="utf8"))
            if (status["all_passed"] and info["path"]==path and info["bri_sha256"]==sha):
                return info["certificate_sha256"]
        except (OSError,ValueError,KeyError):
            continue
    return None


def validate(rows,rounds):
    if len(rows)!=len(ARMS)*rounds:
        raise ValueError("missing builds")
    lookup={(r["variant"],r["round"]):r for r in rows}
    ref=lookup["original32",1]
    summary=[]
    for order,width in ARMS:
        name=order+str(width)
        part=[lookup[name,j] for j in range(1,rounds+1)]
        for r in part:
            if any(ref[key]!=r[key] for key in INVARIANTS):
                raise ValueError("different certificate or scoring population: "+name)
            if any(r[key]!=part[0][key] for key in COUNTS if key!="max_rss_kb"):
                raise ValueError("non-deterministic work: "+name)
            if (r["block_width"]!=width or
                r["class_pairs"]!=r["containment"]+r["local_pairs"]+r["external_pairs"]
                or r["external_pairs"]<r["right_builds"]):
                raise ValueError("incorrect block accounting: "+name)
            if order=="auto":
                estimates=[(r[f"predicted_items_{k}"],r[f"predicted_builds_{k}"]) for k in range(4)]
                other=lookup["original256",r["round"]]
                if (min(estimates)!=(r["right_items"],r["right_builds"]) or
                    estimates.index(min(estimates))!=r["selected_order"] or
                    estimates[0]!=(other["right_items"],other["right_builds"])):
                    raise ValueError("estimate mismatch")
            elif r["selected_order"]!=int(order=="grouped"):
                raise ValueError("wrong source order")
            if order=="original" and width>32:
                prior=lookup["original32" if width==64 else "original64",r["round"]]
                if any(r[key]>prior[key] for key in ("right_items","right_builds")):
                    raise ValueError("merging aligned blocks increased right work")
        out={k:part[0][k] for k in ("dataset","path","variant",*COUNTS)}
        out["rounds"]=rounds
        for k in TIMES+("max_rss_kb",):
            out[k]=median(p[k] for p in part)
        for k in ("compute_ms","build_total_ms","right_ms","right_items","right_builds"):
            baseline=median(lookup["original32",j][k] for j in range(1,rounds+1))
            out["reduction_"+k]=1-out[k]/baseline if baseline else ""
        summary.append(out)
    return summary


def experiment(root,case,bins,source,path,eps,rounds,limit,rotation):
    if "raw" in source:
        bri=case/"base.bri"
        run_checked(case/"prepare",[exe(bins,"bri_build_core_index"),source["raw"],bri],limit)
    else:
        bri=source["index"] if source["reference"] is None else source["index"]/"base.bri"
    sha=digest(bri)
    if source["reference"] is not None and sha!=source["index_hashes"]["base.bri"]:
        raise ValueError("unexpected source")
    prior=prior_digest(root,case.name,path,sha)
    expected=source["reference"]
    if expected is None:
        expected,_=run_query(bins,case,bri,None,path,eps,5,0,"a5",limit)
    save_json(case/"input.json",dict(path=path,bri=sha,previous=prior,reference=expected))
    rows=[]
    try:
        for j in range(rounds):
            order=ARMS[rotation:]+ARMS[:rotation]
            if j%2:
                order=order[::-1]
            for pos,(method,width) in enumerate(order,1):
                name=method+str(width)
                prefix=case/f"r{j+1}-{name}"
                print(f"[{case.name}] {j+1}/{rounds} {name}",flush=True)
                with tempfile.TemporaryDirectory(dir=case) as tmp:
                    target=Path(tmp)/"view.a13"
                    rec=run_checked(prefix,[exe(bins,"a13"),"build",bri,path,5,"owner",target,0,method,width],limit)
                    valid_build(rec,target,path)
                    if rec["build_order"]!=method:
                        raise ValueError("wrong build executable")
                    certificate=digest(target)
                    row=dict(dataset=case.name,path=path,variant=name,round=j+1,position=pos,
                             certificate_sha256=certificate)
                    row.update({k:int(rec[k]) for k in COUNTS})
                    row.update({k:verified_time(v) for k,v in rec.items() if k.endswith("_ms")})
                    row.update({k:int(v) for k,v in rec.items() if k.startswith("predicted_")})
                    rows.append(row)
                    write_table(case/"builds.tsv",rows)
                    if certificate!=(prior or rows[0]["certificate_sha256"]):
                        raise ValueError("certificate mismatch: "+name)
                    actual,_=run_query(bins,case,bri,target,path,eps,5,len(rows),"a13",limit)
                    if actual!=expected:
                        raise ValueError("result or role hash mismatch: "+name)
                    save_json(case/(prefix.name+"-hashes.json"),actual)
    finally:
        if digest(bri)!=sha:
            raise ValueError("input changed")
    return rows,validate(rows,rounds)

def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a13-order")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a13-order-")))
    print("Results:",run,flush=True)
    builds,summary,errors=[],[],[]
    cases={}
    rounds=0
    try:
        config=os.getenv("A13_CASES")
        if config:
            cases,sources=load_cases(config)
            source=Path(config).resolve()
        else:
            cases={k:CASES[k] for k in ("imdb_large","foursquare","yelp")}
            source,sources=find_source(root,base_only=True)
        if os.getenv("A13_DATASET"):
            name=os.environ["A13_DATASET"]
            cases={name:cases[name]}
        rounds=int(os.getenv("A13_ORDER_ROUNDS","1"))
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if not 1<=rounds<=10 or limit<1:
            raise ValueError("invalid rounds or timeout")
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a13_order",cases=cases,rounds=rounds,
                  source=str(source),arms=ARMS,source_sha256=provenance,
                  scope="Full offline builds on identical BRI. Queries check outputs only."))
        bins=compile_order(build,run)
        for i,(name,(path,eps)) in enumerate(cases.items()):
            case=run/name
            case.mkdir()
            try:
                values,comparison=experiment(root,case,bins,sources[name],path,eps,rounds,limit,i%len(ARMS))
                builds.extend(values)
                summary.extend(comparison)
            except Exception as e:
                errors.append(f"{name}: {e}")
            write_table(run/"builds.tsv",builds)
            write_table(run/"summary.tsv",summary)
    except Exception as e:
        errors.append(str(e))
    finally:
        if not cases or len(summary)!=len(cases)*len(ARMS) or len(builds)!=rounds*len(summary):
            errors.append("incomplete schedule matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(summary)//len(ARMS),builds=len(builds),variants=len(summary)))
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
