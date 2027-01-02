#!/usr/bin/env python3
"""Actual A16 certificate builds. Compare five optional cache modes with grouped64."""
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_a16_reuse import (ROOT,checked,digest,exe,fields,find_bri,read_json,read_table,
                                 save_json,source_run,write_table)
from run_server_a13_full import hashes,run_checked,valid_build,verified_time

MODES=("off","cache32","cache16","adaptive","rank","benefit")
BUDGET=64<<20
BASE=("vertices classes class_pairs common_sum probes stored_edges protected_edges forest "
      "index_bytes containment external_pairs local_pairs").split()
COUNTS=("right_builds right_items cache_bytes cache_rows rank_rows cache_hits saved_items "
        "insert_words restore_words locator_words original_restore_words short_probes direct_hits "
        "binary_hits locator_hits restore_hits index_hits cache_selection").split()
TIMES=("build_total_ms compute_ms load_ms write_ms plan_ms cache_plan_ms fill_ms left_ms "
       "contains_ms right_ms intersection_ms top_ms forest_ms").split()


def schedule(round_id,rotation):
    shift=(0,2,4,1,3,5)[round_id%6]+rotation
    return [MODES[(x+shift)%6] for x in (0,1,5,2,4,3)]


def compile_tools(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("invalid BUILD_JOBS")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release","-DCMAKE_CXX_COMPILER=g++",
             "-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","a13",
             "bri_build_index","diagnose_a16_reuse"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A16_DIRECT_BIN=str(bins))
    env.pop("A16_DIRECT_CSV",None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a16_direct.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    return bins


def references(root,source,name,path):
    info=read_json(source/name/"input.json")
    eps=read_json(source/"environment.json")["cases"][name][1]
    prior=fields(source/name/"m5.log")
    if (info["path"]!=path or prior["build_order"]!="grouped" or prior["block_width"]!="64"
            or prior["maximum"]!="5" or prior["layout"]!="owner"):
        raise ValueError("incorrect A14 reference")
    builds=[r for r in read_table(source/"builds.tsv") if r["dataset"]==name and r["variant"]=="m5"]
    if len(builds)!=1 or builds[0]["path"]!=path:
        raise ValueError("missing historical M=5 SHA-256")
    matches={}
    for mu in (5,6):
        values={(r["result_sha256"],r["roles_sha256"]) for r in read_table(source/"queries.tsv")
                if r["dataset"]==name and r["path"]==path and r["epsilon"]==eps and
                   r["mu"]==str(mu) and r["arm"]=="a5"}
        if len(values)!=1:
            raise ValueError("missing or conflicting historical A5 outputs")
        matches[mu]=dict(zip(("result","roles"),values.pop()))
    predicted=None
    for old in sorted(root.glob("*-a16-reuse-*"),reverse=True):
        if not (old/name/"source.json").is_file() or not (old/"status.json").is_file():
            continue
        meta=read_json(old/name/"source.json")
        if meta["bri"]!=info["bri"] or meta["path"]!=path or not read_json(old/"status.json")["all_passed"]:
            continue
        predicted=next(r for r in read_table(old/"summary.tsv") if r["dataset"]==name
                       and r["policy"]=="density" and int(r["budget"])==BUDGET)
        break
    return info["bri"],eps,prior,builds[0]["sha256"],matches,predicted


def validate_record(r,mode,prior,predicted):
    if (r["build_order"]!="grouped" or int(r["block_width"])!=64 or
        any(int(r[k])!=int(prior[k]) for k in BASE) or r.get("cache_mode","off")!=mode):
        raise ValueError("score population, cache mode or certificate changed")
    if mode!="off" and (int(r["cache_budget"])!=BUDGET or int(r["cache_bytes"])>BUDGET
                        or int(r["cache_fallback"])):
        raise ValueError("budget or unexpected cache fallback")
    for main,delta in (("right_builds","cache_hits"),("right_items","saved_items")):
        if int(r[main])+int(r.get(delta,0))!=int(prior[main]):
            raise ValueError("right request accounting mismatch")
    if mode=="off":
        return
    if sum(int(r[k+"_hits"]) for k in ("direct","locator","binary","restore","index"))!=int(r["cache_hits"]):
        raise ValueError("incomplete hit accounting")
    if int(r["restore_words"])+int(r["locator_words"])>int(r["original_restore_words"]):
        raise ValueError("unexpected preparation count")
    if mode in ("cache32","cache16") and int(r["restore_words"])!=int(r["original_restore_words"]):
        raise ValueError("expected original restoration")
    if predicted and mode!="benefit":
        for key,oldkey in (("cache_rows","inserts"),("insert_words","insert_words"),("cache_hits","hits"),
                           ("saved_items","saved_items"),("direct_hits","direct_hits"),
                           ("original_restore_words","restore_words")):
            if int(r[key])!=int(predicted[oldkey]):
                raise ValueError("A16 replay disagrees on "+key)


def summarize(rows,rounds):
    lookup={(x["round"],x["mode"]):x for x in rows}
    if len(lookup)!=len(rows) or len(rows)!=len(MODES)*rounds:
        raise ValueError("incomplete set of builds")
    fixed=("cache_selection","cache_rows","insert_words","cache_hits","saved_items",
           "short_probes","original_restore_words","direct_hits")
    summary=[]
    base=median(lookup[k,"off"]["build_total_ms"] for k in range(1,rounds+1))
    for mode in MODES:
        group=[lookup[k,mode] for k in range(1,rounds+1)]
        ref=group[0]
        if any(row[key]!=ref[key] for row in group for key in COUNTS):
            raise ValueError("non-deterministic cache counts")
        if mode not in ("off","benefit") and any(ref[k]!=lookup[1,"cache32"][k] for k in fixed):
            raise ValueError("fixed selection changed")
        item={k:ref[k] for k in ("dataset","mode","sha256",*COUNTS)}
        for key in [*TIMES,"process_ms","child_cpu_ms"]:
            item[key]=median(x[key] for x in group)
        item.update(rounds=rounds,min_ms=min(x["build_total_ms"] for x in group),
                    max_ms=max(x["build_total_ms"] for x in group),
                    peak_rss_kb=max(x["max_rss_kb"] for x in group),
                    speedup=base/item["build_total_ms"] if item["build_total_ms"] else "",
                    wins=sum(x["build_total_ms"]<lookup[x["round"],"off"]["build_total_ms"] for x in group))
        summary.append(item)
    return summary


def experiment(root,source,case,path,bins,rounds,rotation,limit):
    sha,eps,prior,expected,refs,predicted=references(root,source,case.name,path)
    bri=find_bri(source,case.name,sha)
    save_json(case/"source.json",dict(path=path,bri=sha,certificate=expected,epsilon=eps,
                                     queries=refs,density=predicted))
    records=[]
    for k in range(rounds):
        for pos,mode in enumerate(schedule(k,rotation),1):
            prefix=f"r{k+1}-{mode}"
            print(f"[{case.name}] {k+1}/{rounds} {mode}",flush=True)
            with tempfile.TemporaryDirectory(dir=case) as tmp:
                target=Path(tmp)/"index.a13"
                app=exe(bins,"a13")
                cmd=[app,"build",bri,path,5,"owner",target,0,"grouped",64]
                if mode!="off":
                    cmd.extend([mode,BUDGET])
                before=os.times()
                r=run_checked(case/prefix,cmd,limit)
                after=os.times()
                cpu=after.children_user+after.children_system-before.children_user-before.children_system
                valid_build(r,target,path)
                validate_record(r,mode,prior,predicted)
                actual=digest(target)
                if actual!=expected:
                    raise ValueError("full certificate SHA-256 mismatch: "+prefix)
                row=dict(dataset=case.name,mode=mode,round=k+1,position=pos,sha256=actual,
                         max_rss_kb=int(r["max_rss_kb"]),process_ms=verified_time(r["elapsed_s"])*1000,
                         child_cpu_ms=max(0,cpu*1000))
                row.update({key:int(r.get(key,0)) for key in BASE+COUNTS})
                row.update({key:verified_time(r.get(key,0)) for key in TIMES})
                for mu in (5,6):
                    action="query" if mu==5 else "query-plus"
                    qr=run_checked(case/f"{prefix}-mu{mu}",[app,action,target,path,eps,mu,tmp],limit)
                    found=hashes(Path(tmp),eps,mu)
                    if (qr["algorithm"]!=("a13_query" if mu==5 else "a14_query")
                        or int(qr["mu"])!=mu or found!=refs[mu]):
                        raise ValueError(f"query mismatch: {prefix}, mu={mu}")
                    row.update({f"mu{mu}_{key}":value for key,value in found.items()})
                records.append(row)
                write_table(case/"builds.tsv",records)
                print(f"  total {row['build_total_ms']/1000:.3f}s, "
                      f"cache plan {row['cache_plan_ms']/1000:.3f}s, hits {row['cache_hits']}",flush=True)
    if digest(bri)!=sha:
        raise ValueError("changed input")
    return records,summarize(records,rounds)


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a16-direct")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+"a16-direct-"))
    print("Results:",run,flush=True)
    errors,builds,summary=[],[],[]
    cases={}
    rounds=0
    try:
        source,cases=source_run(root)
        rounds=int(os.getenv("A16_ROUNDS","3"))
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if not 1<=rounds<=6 or limit<1:
            raise ValueError("invalid rounds or timeout")
        print("A14 source:",source,"full builds:",len(cases)*rounds*len(MODES),flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for folder in ("src","experiments")
                    for p in (ROOT/folder).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a16_direct",cases=cases,source=str(source),
                  source_sha256=provenance,modes=MODES,budget=BUDGET,rounds=rounds,
                  scope="full owner grouped64 builds; query hashes validated separately"))
        bins=compile_tools(build,run)
        for rotation,(name,path) in enumerate(cases.items()):
            case=run/name
            case.mkdir()
            try:
                rows,totals=experiment(root,source,case,path,bins,rounds,rotation,limit)
                builds.extend(rows)
                summary.extend(totals)
            except Exception as error:
                errors.append(f"{name}: {error}")
            write_table(run/"builds.tsv",builds)
            write_table(run/"summary.tsv",summary)
    except Exception as error:
        errors.append(str(error))
    finally:
        if not cases or len(summary)!=len(cases)*len(MODES) or len(builds)!=rounds*len(summary):
            errors.append("incomplete matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,rounds=rounds,
                  validated_datasets=len(summary)//len(MODES),builds=len(builds),
                  query_checks=2*len(builds),variants=len(summary)))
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
