#!/usr/bin/env python3
"""Complete A13 construction, persisted multi-parameter queries and matched controls."""
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_majority import ROOT,checked,digest,hashes,measured,save_json,write_table
from run_server_majority_diagnosis import CASES,find_source
from run_server_v3a12 import exe,load_cases


def compile_tools(build,run,fresh):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release","-DCMAKE_CXX_COMPILER=g++",
             "-DBUILD_PSCAN_BASELINE="+("ON" if fresh else "OFF")],run/"configure.log")
    targets=["a13","bri_build_index","bri_build_core_index","bri_query_ordered_a5_components",
             "bri_query_ordered_v3a5_1024"]
    if fresh:
        targets.append("pscan_baseline")
    checked(["cmake","--build",build,"--parallel",jobs,"--target",*targets],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A13_FULL_BIN=str(bins))
    env.pop("A13_FULL_CSV",None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a13_full.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    return bins


def run_checked(prefix,command,limit):
    rec=measured(prefix,command,limit)
    if rec["status"]!=0:
        raise RuntimeError(f"{prefix.name} failed with exit {rec['status']}")
    return rec


def verified_time(x):
    v=float(x)
    if not math.isfinite(v) or v<0:
        raise ValueError("invalid time")
    return v


def valid_build(rec,cert,path):
    n,g,m,k=map(int,(rec["vertices"],rec["classes"],rec["class_pairs"],rec["stored_edges"]))
    protected,forest,residual=map(int,(rec["protected_edges"],rec["forest"],rec["residual"]))
    size=cert.stat().st_size
    if (rec["algorithm"]!="a13_build" or int(rec["maximum"])!=5 or rec["layout"]!="owner" or
        not 0<=g<=n or not 0<=forest<=min(residual,max(0,g-1)) or
        protected+residual!=m or k!=protected+forest or not 0<=k<=min(m,max(0,5*g-1)) or
        size!=int(rec["index_bytes"]) or int(rec["edge_bytes"])!=12*k or
        size!=64+len(path.encode())+4*(n+g)+12*k+int(rec["role_bytes"])):
        raise ValueError("invalid A13 partition or file size")
    for key in ("compute_ms","write_ms","build_total_ms","load_ms","forest_ms","score_and_top_ms"):
        verified_time(rec[key])


def benchmark_hinscan(case,bins,bri,path,eps,reference,limit):
    # Matches the earlier reconstruction: materialize + upstream pSCAN,
    # compute only. Upstream does not report full HINSCAN roles.
    with tempfile.TemporaryDirectory(dir=case) as tmp:
        target=Path(tmp)/"projection"
        mat=run_checked(case/"materialize",[exe(bins,"a13"),"project",bri,path,target],limit)
        run_checked(case/"pscan",[exe(bins,"pscan_baseline"),target,eps,4,"output"],limit)
        text=(case/"pscan.log").read_text(errors="replace")
        elapsed=re.search(r"Total time without IO:\s*(\d+)",text)
        if not elapsed or digest(target/f"result-{eps}-4.txt")!=reference["result"]:
            raise ValueError("pSCAN cluster hash or timing mismatch")
        return verified_time(mat["materialize_ms"])+int(elapsed[1])/1000


def run_query(bins,case,bri,cert,path,eps,mu,seq,arm,limit):
    with tempfile.TemporaryDirectory(dir=case) as tmp:
        if arm=="a13":
            cmd=[exe(bins,"a13"),"query",cert,path,eps,mu,tmp]
        elif mu==5:
            cmd=[exe(bins,"bri_query_ordered_a5_components"),bri,path,eps,mu,tmp,"no_endpoint"]
        else:
            cmd=[exe(bins,"bri_query_ordered_v3a5_1024"),bri,path,eps,mu,tmp]
        rec=run_checked(case/f"q{seq:03d}-{arm}",cmd,limit)
        if arm=="a13" and rec.get("algorithm")!="a13_query":
            raise ValueError("unexpected fallback")
        if int(rec["mu"])!=mu:
            raise ValueError("wrong mu")
        result=hashes(Path(tmp),eps,mu)
        row=dict(dataset=case.name,path=path,epsilon=eps,mu=mu,arm=arm,sequence=seq,
                 load_ms=verified_time(rec["load_ms" if arm=="a13" else "base_relation_load_ms"]),
                 compute_ms=verified_time(rec["online_compute_ms"]),
                 output_ms=verified_time(rec["output_write_ms"]),
                 total_ms=verified_time(rec["online_with_output_ms"]),
                 process_ms=verified_time(rec["elapsed_s"])*1000,rss_kb=int(rec["max_rss_kb"]),
                 result_sha256=result["result"],roles_sha256=result["roles"])
        return result,row


def queries(primary):
    other="0.9" if Fraction(primary)==Fraction(1,2) else "0.5"
    return [(eps,mu) for eps in (primary,other) for mu in (5,2,3,4)]


def compare(group,built):
    r=group[0]
    out={k:r[k] for k in ("dataset","path","epsilon","mu")}
    if len({(x["result_sha256"],x["roles_sha256"]) for x in group})!=1:
        raise ValueError("cluster or role mismatch")
    for arm in ("a5","a13"):
        parts=[x for x in group if x["arm"]==arm]
        if len(parts)*2!=len(group):
            raise ValueError("incomplete matched queries")
        out["rounds"]=len(parts)
        for key in ("load_ms","compute_ms","output_ms","total_ms","process_ms","rss_kb"):
            out[arm+"_"+key]=median(x[key] for x in parts)
    for key in ("compute_ms","total_ms"):
        a,b=out["a5_"+key],out["a13_"+key]
        out["speedup_"+key[:-3]]=a/b if b else ""
        cost=float(built["compute_ms" if key=="compute_ms" else "build_total_ms"])
        out["break_even_"+key[:-3]]=math.ceil(cost/(a-b)) if a>b else ""
    return out

def analyze(case,bins,source,path,primary,repeats,limit,pair_limit,fresh,errors):
    if "raw" in source:
        bri=case/"base.bri"
        run_checked(case/"prepare",[exe(bins,"bri_build_core_index"),source["raw"],bri],limit)
    else:
        bri=source["index"] if source["reference"] is None else source["index"]/"base.bri"
    sha=digest(bri)
    if source["reference"] is not None and sha!=source["index_hashes"]["base.bri"]:
        raise ValueError("wrong BRI")
    cert=case/"owner.a13"
    print(f"[{case.name}] full owner build",flush=True)
    checked([exe(bins,"a13"),"plan",bri],case/"plan.tsv")
    planned=path in {line.split("\t")[0] for line in (case/"plan.tsv").read_text().splitlines()}
    rec=run_checked(case/"build_index",[exe(bins,"a13"),"build",bri,path,5,"owner",cert,pair_limit],limit)
    valid_build(rec,cert,path)
    keylist="vertices classes projected_edges class_pairs protected_edges residual forest stored_edges batches edge_bytes role_bytes index_bytes max_rss_kb".split()
    built=dict(dataset=case.name,path=path,planned=planned,bri_bytes=bri.stat().st_size,
               bri_sha256=sha,certificate_sha256=digest(cert),**{k:int(rec[k]) for k in keylist},
               **{k:verified_time(v) for k,v in rec.items() if k.endswith("_ms")})
    save_json(case/"index.json",built)
    records,summary=[],[]
    primary_ref=None
    try:
        for i,(eps,mu) in enumerate(queries(primary)):
            print(f"[{case.name}] epsilon={eps} mu={mu}",flush=True)
            group=[]
            for j in range(repeats if i==0 else 1):
                order=("a5","a13") if (i+j)%2==0 else ("a13","a5")
                for arm in order:
                    actual,row=run_query(bins,case,bri,cert,path,eps,mu,len(records)+1,arm,limit)
                    if not i:
                        if source["reference"] is not None and actual!=source["reference"]:
                            raise ValueError("historical output mismatch")
                        primary_ref=actual
                    row["round"]=j+1
                    records.append(row)
                    group.append(row)
            summary.append(compare(group,built))
            write_table(case/"queries.tsv",records)
            write_table(case/"summary.tsv",summary)
        baseline=summary[0]
        if source["reference"] is not None:
            hist=json.loads((source["index"].parent/path/"baseline.json").read_text())
            if hist["result_sha256"]!=primary_ref["result"]:
                raise ValueError("historical reconstruction hash mismatch")
            baseline["historical_hinscan_ms"]=1000*verified_time(hist["compute_s"])
        if fresh:
            print(f"[{case.name}] materialization and pSCAN reconstruction",flush=True)
            try:
                value=benchmark_hinscan(case,bins,bri,path,primary,primary_ref,limit)
                baseline["fresh_hinscan_ms"]=value
                baseline["fresh_hinscan_speedup"]=value/baseline["a13_compute_ms"] if baseline["a13_compute_ms"] else ""
            except Exception as e:
                errors.append(f"{case.name} pSCAN: {e}")
        write_table(case/"summary.tsv",summary)
    finally:
        if digest(bri)!=sha or digest(cert)!=built["certificate_sha256"]:
            raise ValueError("BRI or certificate changed")
    return built,records,summary


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a13-full-")))
    print("Results:",run,flush=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a13-full")).resolve()
    offline,records,summary,errors=[],[],[],[]
    cases={}
    repeats=0
    try:
        custom=os.getenv("A13_CASES")
        if custom:
            cases,sources=load_cases(custom)
            source=Path(custom).resolve()
        else:
            cases={k:CASES[k] for k in ("imdb_large","foursquare","yelp")}
            source,sources=find_source(root,base_only=True)
        dataset=os.getenv("A13_DATASET")
        if dataset:
            cases={dataset:cases[dataset]}
        repeats=int(os.getenv("A13_ROUNDS","3"))
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        pair_limit=int(os.getenv("A13_PAIR_LIMIT","0"))
        baseline=os.getenv("A13_HINSCAN","auto")
        if not 1<=repeats<=100 or limit<=0 or pair_limit<0 or baseline not in ("0","1","auto"):
            raise ValueError("invalid rounds, time limit, pair limit or baseline flag")
        available=all((ROOT/"third_party/pscan"/p).is_file() for p in
                      ("main.cpp","Graph.cpp","Utility.cpp","Graph.h","Utility.h"))
        fresh=baseline=="1" or (baseline=="auto" and available and not custom)
        if fresh and not available:
            raise ValueError("missing third_party/pscan sources")
        print("Cases:",list(cases),"fresh pSCAN:",fresh,flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments","third_party/pscan")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a13_full",cases=cases,maximum=5,
                  rounds=repeats,pair_limit=pair_limit,source=str(source),source_sha256=provenance,
                  fresh_hinscan=fresh,scope="One named path per case. A5 includes FLI. A13 build separate. "
                  "HINSCAN reconstruction computes clusters only, no complete roles."))
        bins=compile_tools(build,run,fresh)
        for name,(path,eps) in cases.items():
            case=run/name
            case.mkdir()
            try:
                b,q,m=analyze(case,bins,sources[name],path,eps,repeats,limit,pair_limit,fresh,errors)
                offline.append(b)
                records.extend(q)
                summary.extend(m)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            write_table(run/"offline.tsv",offline)
            write_table(run/"queries.tsv",records)
            write_table(run/"summary.tsv",summary)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        n=len(cases)
        if not n or len(offline)!=n or len(records)!=2*n*(repeats+7) or len(summary)!=8*n:
            errors.append("incomplete A13 benchmark")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,validated_datasets=len(offline),
                  queries=len(records),comparisons=len(summary)))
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
