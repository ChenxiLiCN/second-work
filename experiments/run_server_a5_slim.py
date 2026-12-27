#!/usr/bin/env python3
"""Four-way A5-Slim controls. No tuning from the timed queries."""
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

from run_server_ablation import fields
from run_server_majority import ROOT,MU,checked,digest,hashes,measured,save_json,write_table
from run_server_majority_diagnosis import CASES,find_source
from run_server_ordered_v2 import check_cache_counts,check_schedule
from run_server_a5_components import KEYS,INVARIANTS,DIRECT

ARMS=("full","no_endpoint","no_owner","slim")
ORDERS=tuple(tuple(ARMS[(i+j)%4] for j in (0,1,3,2)) for i in range(4))
PILOT=("pilot_owner_selected","pilot_sources","pilot_queries","pilot_viable","pilot_accepts",
       "pilot_rejects","pilot_work","pilot_limit","pilot_incomplete","pilot_buckets","pilot_ms")
TARGETS={"full":"v3a5_1024","no_endpoint":"a5_components","no_owner":"a5_components","slim":"v3slim"}


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    cmd=[exe(bins,"bri_query_ordered_"+TARGETS[arm]),index,path,eps,MU,out]
    if arm in ("no_endpoint","no_owner"):
        cmd.append(arm)
    return cmd


def metrics(arm,m):
    expected=dict(status=0,algorithm="ordered_"+TARGETS[arm],
                  semantics_version="hinscan_nonindependent_v1",mu="5",mu_counts_self="1",
                  pscan_other_mu="4",block_mode="9",witness_prefix="1",cache_budget_mib="32",
                  early_probes="0",early_skips="0",reverse_witness="0",witness_reuse="0")
    if arm in ("no_endpoint","no_owner"):
        expected["component_arm"]=arm
    for key,value in expected.items():
        if m.get(key)!=value:
            raise ValueError(f"{arm}: invalid {key}: {m.get(key)}")
    r=dict(variant=arm)
    for k in KEYS+PILOT:
        v=(float if k.endswith("_ms") else int)(m[k])
        if not math.isfinite(v) or v<0:
            raise ValueError(f"{arm}: invalid {k}")
        r[k]=v
    if not r["online_compute_ms"] or not r["max_rss_kb"]:
        raise ValueError(f"{arm}: missing measurement")
    check_cache_counts(r)
    return r


def check(records):
    if set(records)!=set(ARMS):
        raise ValueError("missing controls")
    base,on,off,auto=[records[k] for k in ARMS]
    check_schedule(list(records.values()),base)
    n=base["target_vertices"]
    for arm,r in records.items():
        if r["variant"]!=arm or any(r[k]!=base[k] for k in (
                "projected_edges","core_vertices","clusters","used_roundtrip_metadata",
                "posting_accepts","mask_build_words","mask_data_bytes","positive_capacity")):
            raise ValueError(f"{arm}: changed input or schedule")
        if (r["mask_rows1024"]!=n or r["mask_read_words"]!=32*r["mask_tests"]
                or r["mask_tests"]!=r["mask_rejects"]+r["exact_similarity_checks"]
                or sum(r[k] for k in DIRECT)!=sum(base[k] for k in DIRECT)
                or r["spilled_rows"] or r["rechecks"]):
            raise ValueError(f"{arm}: invalid work counters")
        if arm!="full" and r["endpoint_accepts"]:
            raise ValueError("retained endpoint shortcut")
        if arm!="slim" and any(r[k] for k in PILOT):
            raise ValueError("selector ran in control")
    if on["summary_bytes"]+4*n!=base["summary_bytes"] or off["summary_bytes"]>=on["summary_bytes"]:
        raise ValueError("unexpected summary storage")
    if off["disjoint_accepts"] or off["disjoint_rejects"]:
        raise ValueError("unexpected disjoint proof")
    if not 0<=on["exact_similarity_checks"]-base["exact_similarity_checks"]<=base["endpoint_accepts"]:
        raise ValueError("endpoint counter mismatch")
    hits=auto["pilot_accepts"]+auto["pilot_rejects"]
    possible=hits+auto["pilot_incomplete"]
    if (not hits<=auto["pilot_viable"]<=auto["pilot_queries"]<=auto["pilot_sources"]<=128
            or auto["pilot_work"]>auto["pilot_limit"] or not 4096<=auto["pilot_limit"]<=262144
            or auto["pilot_buckets"]>4096 or possible>auto["pilot_queries"]
            or auto["pilot_owner_selected"]!=int(possible>=2 and 32*possible>=auto["pilot_queries"])):
        raise ValueError("inconsistent pilot decision")
    chosen=on if auto["pilot_owner_selected"] else off
    for k in INVARIANTS:
        if chosen[k]!=auto[k]:
            raise ValueError(f"pilot changed {k} on selected path")


def compile_suite(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    targets=["bri_query_ordered_"+v for v in sorted(set(TARGETS.values()))]
    checked(["cmake","--build",build,"--parallel",jobs,"--target","verify_adaptive_fli",
             "bri_build_index","bri_build_core_index",*targets],run/"build.log")
    bins=build/"bin"
    with tempfile.TemporaryDirectory(dir=run) as tmp:
        checked([bins/"verify_adaptive_fli",tmp],run/"verify.log")
    v=fields(run/"verify.log")
    if (v.get("all_passed")!="1" or int(v.get("slim_runs",0))<500
            or int(v["slim_runs"])*int(v["component_variants"])!=int(v["component_runs"])):
        raise RuntimeError("incomplete slim regression")
    env=dict(os.environ,A5_SLIM_BIN=str(bins))
    env.pop("A5_SLIM_LOCAL_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_a5_slim.py","-v"],check=True,stdout=log,
                       stderr=subprocess.STDOUT,env=env)
    return bins


def experiment(bins,case,source,path,eps,limit):
    index=source["index"]/"base.bri"
    rounds=[]
    try:
        for turn,order in enumerate(ORDERS,1):
            records={}
            for pos,arm in enumerate(order,1):
                prefix=case/f"{turn}-{arm}"
                print(f"[{case.name} {turn}/4 {pos}/4] {arm}",flush=True)
                with tempfile.TemporaryDirectory(dir=case) as tmp:
                    m=measured(prefix,command(bins,arm,index,path,eps,tmp),limit)
                    record=metrics(arm,m)
                    actual=hashes(Path(tmp),eps)
                    save_json(case/(prefix.name+"-hashes.json"),actual)
                    if actual!=source["reference"]:
                        raise ValueError(f"{arm}: cluster or role hash mismatch")
                records[arm]=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU,
                                  round=turn,position=pos,**record)
            check(records)
            rounds.append(records)
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed")
    for arm in ARMS:
        for k in INVARIANTS+PILOT[:-1]:
            if any(r[arm][k]!=rounds[0][arm][k] for r in rounds[1:]):
                raise ValueError(f"{arm}: unstable {k}")
    return rounds


def summarize(rounds):
    for arm in ARMS:
        s=dict(rounds[0][arm])
        del s["round"],s["position"]
        for k in KEYS+PILOT:
            if k.endswith("_ms"):
                s[k]=median(r[arm][k] for r in rounds)
        s["max_rss_kb"]=max(r[arm]["max_rss_kb"] for r in rounds)
        s["paired_ratio_vs_full"]=median(r[arm]["online_compute_ms"]/r["full"]["online_compute_ms"]
                                           for r in rounds)
        s["faster_rounds"]=sum(r[arm]["online_compute_ms"]<r["full"]["online_compute_ms"] for r in rounds)
        s["selected_control"]=("no_endpoint" if s["pilot_owner_selected"] else "no_owner") if arm=="slim" else ""
        yield s


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data benchmark on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a5-slim")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a5-slim-")))
    print("Results:",run,flush=True)
    rows,summary,errors=[],[],[]
    try:
        source,sources=find_source(root,base_only=True)
        print("Verified BRI source:",source,flush=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("positive LIMIT_SECONDS required")
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a5_slim",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,orders=ORDERS,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Online includes FLI, masks, selection and clustering. "
                    "Excludes BRI load and output. Median times, max RSS, invariant work."))
        bins=compile_suite(build,run)
        for name,(path,eps) in CASES.items():
            case=run/name
            case.mkdir()
            try:
                rounds=experiment(bins,case,sources[name],path,eps,limit)
                rows.extend(row for r in rounds for row in r.values())
                summary.extend(summarize(rounds))
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"runs.tsv",rows)
            write_table(run/"summary.tsv",summary)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(rows)!=len(CASES)*len(ARMS)*len(ORDERS):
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
