#!/usr/bin/env python3
"""A13 matched full builds. No sampling, new projection or pSCAN rerun."""
import argparse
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
CONFIRM=(("original",32),("grouped",32),("grouped",64),("grouped",256),("cost",256),("auto",256))
# Each comparison is (reference, treatment). Ratios > 1 favor the treatment.
CONTRASTS=(("original32","grouped32"),("grouped32","grouped64"),
           ("grouped64","grouped256"),("grouped32","grouped256"),
           ("grouped256","cost256"),("auto256","cost256"),("grouped32","auto256"))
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


def schedule(round_index,rotation,confirm=False):
    if not confirm:
        order=ARMS[rotation:]+ARMS[:rotation]
        return order[::-1] if round_index%2 else order
    # Williams design. Even shifts first: each arm occupies one position
    # in each third after three rounds. Six rounds balance directed neighbors.
    shift=(0,2,4,1,3,5)[round_index%6]+rotation
    return tuple(CONFIRM[(i+shift)%6] for i in (0,1,5,2,4,3))


def validate(rows,rounds,confirm=False,rotation=0):
    arms=CONFIRM if confirm else ARMS
    if len(rows)!=len(arms)*rounds:
        raise ValueError("missing builds")
    lookup={(r["variant"],r["round"]):r for r in rows}
    if len(lookup)!=len(rows):
        raise ValueError("duplicate build")
    if confirm:
        for j in range(rounds):
            for pos,(method,width) in enumerate(schedule(j,rotation,True),1):
                row=lookup.get((method+str(width),j+1))
                if not row or row["position"]!=pos:
                    raise ValueError("unexpected run order")
    ref=lookup["original32",1]
    summary=[]
    for order,width in arms:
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
                if (min(estimates)!=(r["right_items"],r["right_builds"]) or
                    estimates.index(min(estimates))!=r["selected_order"]):
                    raise ValueError("estimate mismatch")
                for k,alternative in ((0,"original256"),(1,"grouped256"),(3,"cost256")):
                    other=lookup.get((alternative,r["round"]))
                    if other and estimates[k]!=(other["right_items"],other["right_builds"]):
                        raise ValueError("estimate differs from "+alternative)
                    if other and k==r["selected_order"] and any(
                        r[field]!=other[field] for field in ("local_pairs","external_pairs","scratch_bytes")):
                        raise ValueError("auto order disagrees with selected schedule")
                if any(estimates[k]!=(part[0][f"predicted_items_{k}"],part[0][f"predicted_builds_{k}"])
                       for k in range(4)):
                    raise ValueError("inconsistent planner")
            elif r["selected_order"]!={"original":0,"grouped":1,"cost":3}[order]:
                raise ValueError("wrong source order")
            if order in ("original","grouped") and width>32:
                prior=lookup[order+("32" if width==64 else "64"),r["round"]]
                if any(r[key]>prior[key] for key in ("right_items","right_builds")):
                    raise ValueError("merging aligned blocks increased right work")
        out={k:part[0][k] for k in ("dataset","path","variant",*COUNTS)}
        out["rounds"]=rounds
        for k in TIMES+("max_rss_kb",):
            out[k]=median(p[k] for p in part)
        if confirm:
            for k in ("build_total_ms","compute_ms","child_cpu_ms","process_ms"):
                values=[p[k] for p in part]
                out[k]=median(values)
                out["min_"+k]=min(values)
                out["max_"+k]=max(values)
            out["peak_rss_kb"]=max(p["max_rss_kb"] for p in part)
        for k in ("compute_ms","build_total_ms","right_ms","right_items","right_builds"):
            baseline=median(lookup["original32",j][k] for j in range(1,rounds+1))
            out["reduction_"+k]=1-out[k]/baseline if baseline else ""
        summary.append(out)
    return summary


def paired_comparisons(rows,rounds):
    lookup={(r["variant"],r["round"]):r for r in rows}
    pairs=[]
    for baseline,treatment in CONTRASTS:
        for j in range(1,rounds+1):
            a,b=lookup[baseline,j],lookup[treatment,j]
            row=dict(dataset=a["dataset"],path=a["path"],round=j,baseline=baseline,
                     treatment=treatment,baseline_position=a["position"],position=b["position"],
                     same_schedule=int(a["selected_order"]==b["selected_order"] and
                                       a["block_width"]==b["block_width"]))
            for k in ("build_total_ms","compute_ms","plan_ms","right_ms","intersection_ms",
                      "right_items","right_builds","child_cpu_ms","max_rss_kb"):
                row["saved_"+k]=a[k]-b[k]
            for k in ("build_total_ms","compute_ms","child_cpu_ms"):
                row["ratio_"+k]=a[k]/b[k] if b[k]>0 else ""
            pairs.append(row)
    return pairs


def experiment(root,case,bins,source,path,eps,rounds,limit,rotation,confirm=False):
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
            order=schedule(j,rotation,confirm)
            for pos,(method,width) in enumerate(order,1):
                name=method+str(width)
                prefix=case/f"r{j+1}-{name}"
                print(f"[{case.name}] {j+1}/{rounds} {name}",flush=True)
                with tempfile.TemporaryDirectory(dir=case) as tmp:
                    target=Path(tmp)/"view.a13"
                    start=os.times()
                    rec=run_checked(prefix,[exe(bins,"a13"),"build",bri,path,5,"owner",target,0,method,width],limit)
                    stop=os.times()
                    valid_build(rec,target,path)
                    if rec["build_order"]!=method:
                        raise ValueError("wrong build executable")
                    certificate=digest(target)
                    row=dict(dataset=case.name,path=path,variant=name,round=j+1,position=pos,
                             certificate_sha256=certificate)
                    row.update({k:int(rec[k]) for k in COUNTS})
                    row.update({k:verified_time(v) for k,v in rec.items() if k.endswith("_ms")})
                    row.update({k:int(v) for k,v in rec.items() if k.startswith("predicted_")})
                    if confirm:
                        # Sequential child processes. Include timeout and time
                        # wrappers, but not digest checks or the query process.
                        row["child_cpu_ms"]=round(1000*((stop.children_user-start.children_user)+
                                                      (stop.children_system-start.children_system)),3)
                        row["process_ms"]=verified_time(rec["elapsed_s"])*1000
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
    return rows,validate(rows,rounds,confirm,rotation)

def main(confirm=False):
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    arms=CONFIRM if confirm else ARMS
    tag="a13-confirm" if confirm else "a13-order"
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a13-order")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+tag+"-"))
    print("Results:",run,flush=True)
    builds,summary,errors=[],[],[]
    comparisons=[]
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
        rounds=int(os.getenv("A13_ORDER_ROUNDS","3" if confirm else "1"))
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if not 1<=rounds<=10 or limit<1:
            raise ValueError("invalid rounds or timeout")
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        print("Full builds:",len(cases)*rounds*len(arms),flush=True)
        save_json(run/"environment.json",dict(version=tag.replace("-","_"),cases=cases,rounds=rounds,
                  source=str(source),arms=arms,source_sha256=provenance,
                  contrasts=CONTRASTS if confirm else [],
                  scope="Full offline builds on identical BRI. Queries check outputs only."))
        bins=compile_order(build,run)
        for i,(name,(path,eps)) in enumerate(cases.items()):
            case=run/name
            case.mkdir()
            try:
                values,comparison=experiment(root,case,bins,sources[name],path,eps,rounds,limit,i%len(arms),confirm)
                if confirm:
                    comparisons.extend(paired_comparisons(values,rounds))
                builds.extend(values)
                summary.extend(comparison)
            except Exception as e:
                errors.append(f"{name}: {e}")
            write_table(run/"builds.tsv",builds)
            write_table(run/"summary.tsv",summary)
            if confirm:
                write_table(run/"paired.tsv",comparisons)
    except Exception as e:
        errors.append(str(e))
    finally:
        if not cases or len(summary)!=len(cases)*len(arms) or len(builds)!=rounds*len(summary):
            errors.append("incomplete schedule matrix")
        if confirm and len(comparisons)!=len(cases)*rounds*len(CONTRASTS):
            errors.append("incomplete paired comparisons")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(summary)//len(arms),builds=len(builds),variants=len(summary),
                  paired_rows=len(comparisons)))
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
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm",action="store_true",help="compare grouped widths and fixed cost order in balanced rounds")
    raise SystemExit(main(parser.parse_args().confirm))
