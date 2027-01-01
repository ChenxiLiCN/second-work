#!/usr/bin/env python3
"""Check complete M=5 -> M=4 replay against a fresh build and both M+1 queries against A5."""
from fractions import Fraction
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

import run_server_a13_full as full
from run_server_a13_order import prior_digest
from run_server_a13_full import (ROOT,CASES,digest,exe,find_source,load_cases,run_checked,
                                save_json,verified_time,write_table)


def compile_range(build,run):
    bins=full.compile_tools(build,run,False)
    env=dict(os.environ,A14_BIN_DIR=str(bins))
    env.pop("A14_CPP_ALL",None)
    with (run/"a14_tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a14_cpp.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    return bins


def build_views(case,bins,bri,path,limit,prior,reverse):
    app=exe(bins,"a13")
    files={name:case/(name+".a13") for name in ("m5","m4","replay")}
    records={}
    order=("m4","m5") if reverse else ("m5","m4")
    for name in (*order,"replay"):
        target=files[name]
        print(f"[{case.name}] {name}",flush=True)
        if name=="replay":
            cmd=[app,"shrink",files["m5"],4,target]
        else:
            cmd=[app,"build",bri,path,int(name[1]),"owner",target,0,"grouped",64]
        r=run_checked(case/name,cmd,limit)
        sha=digest(target)
        n=target.stat().st_size
        if int(r["index_bytes"])!=n or int(r["maximum"])!=(5 if name=="m5" else 4):
            raise ValueError("invalid file size or capacity")
        if name=="replay":
            if (r["algorithm"]!="a14_shrink" or int(r["source_maximum"])!=5 or
                int(r["replayed_edges"])!=records["m5"]["stored_edges"] or
                sha!=records["m4"]["sha256"]):
                raise ValueError("M=4 replay differs from full build")
        else:
            if (r["algorithm"]!="a13_build" or r["layout"]!="owner" or
                r["build_order"]!="grouped" or int(r["block_width"])!=64 or int(r["selected_order"])!=1):
                raise ValueError("wrong schedule")
            if name=="m5":
                full.valid_build(r,target,path)
                if prior and sha!=prior:
                    raise ValueError("historical certificate mismatch")
        row=dict(dataset=case.name,path=path,variant=name,sha256=sha)
        row.update({k:int(r[k]) for k in ("maximum","stored_edges","index_bytes","max_rss_kb",
                    "protected_edges","forest","residual","class_pairs","replayed_edges","vertices",
                    "classes","common_sum","probes","role_bytes") if k in r})
        row.update({k:verified_time(r[k]) for k in ("load_ms","compute_ms","build_total_ms")})
        row["process_ms"]=verified_time(r["elapsed_s"])*1000
        count=row.get("class_pairs",row.get("replayed_edges"))
        if (row["protected_edges"]+row["residual"]!=count or
            row["protected_edges"]+row["forest"]!=row["stored_edges"] or row["forest"]>row["residual"]):
            raise ValueError("invalid edge partition")
        records[name]=row
        write_table(case/"builds.tsv",list(records.values()))
    old,new=records["m5"],records["m4"]
    saved=old["stored_edges"]-new["stored_edges"]
    if (saved<0 or old["index_bytes"]-new["index_bytes"]!=12*saved or
        any(old[k]!=new[k] for k in ("vertices","classes","class_pairs","common_sum","probes","role_bytes")) or
        any(new[k]!=records["replay"][k] for k in ("protected_edges","forest","stored_edges"))):
        raise ValueError("capacity change violated invariants")
    return files,records


def extended(bins,case,cert,path,eps,mu,seq,limit):
    with tempfile.TemporaryDirectory(dir=case) as tmp:
        cmd=[exe(bins,"a13"),"query-plus",cert,path,eps,mu,tmp]
        r=run_checked(case/f"q{seq:03d}-plus",cmd,limit)
        if r["algorithm"]!="a14_query" or int(r["mu"])!=mu:
            raise ValueError("missing direct M+1 hit")
        result=full.hashes(Path(tmp),eps,mu)
        return result,dict(dataset=case.name,path=path,epsilon=eps,mu=mu,sequence=seq,
              load_ms=verified_time(r["load_ms"]),compute_ms=verified_time(r["online_compute_ms"]),
              output_ms=verified_time(r["output_write_ms"]),total_ms=verified_time(r["online_with_output_ms"]),
              process_ms=verified_time(r["elapsed_s"])*1000,rss_kb=int(r["max_rss_kb"]),
              result_sha256=result["result"],roles_sha256=result["roles"])


def experiment(root,case,bins,source,path,primary,limit,rotation):
    if "raw" in source:
        bri=case/"base.bri"
        run_checked(case/"prepare",[exe(bins,"bri_build_core_index"),source["raw"],bri],limit)
    else:
        bri=source["index"] if source["reference"] is None else source["index"]/"base.bri"
    sha=digest(bri)
    if source["reference"] is not None and sha!=source["index_hashes"]["base.bri"]:
        raise ValueError("source BRI changed")
    prior=prior_digest(root,case.name,path,sha)
    save_json(case/"input.json",dict(path=path,bri=sha,prior=prior,reference=source["reference"]))
    files,builds=build_views(case,bins,bri,path,limit,prior,rotation%2)
    rows,summary=[],[]
    other="0.9" if Fraction(primary)==Fraction(1,2) else "0.5"
    for eps,reps in ((primary,3),(other,1)):
        for mu in (5,6):
            print(f"[{case.name}] epsilon={eps} mu={mu}",flush=True)
            arms=["a5","m5","replay"] if mu==5 else ["a5","m5_plus"]
            expected=source["reference"] if eps==primary and mu==5 else None
            group=[]
            for rep in range(reps):
                shift=(rep+rotation)%len(arms)
                for pos,arm in enumerate(arms[shift:]+arms[:shift],1):
                    seq=len(rows)+1
                    if arm in ("a5","m5"):
                        action="a5" if arm=="a5" else "a13"
                        actual,row=full.run_query(bins,case,bri,files["m5"],path,eps,mu,seq,action,limit)
                    else:
                        cert=files["replay" if mu==5 else "m5"]
                        actual,row=extended(bins,case,cert,path,eps,mu,seq,limit)
                    row.update(arm=arm,round=rep+1,position=pos)
                    rows.append(row)
                    group.append(row)
                    write_table(case/"queries.tsv",rows)
                    if expected is None:
                        expected=actual
                    if actual!=expected:
                        raise ValueError(f"cluster or role mismatch at {eps}, mu={mu}, {arm}")
            out=dict(dataset=case.name,path=path,epsilon=eps,mu=mu,rounds=reps)
            for arm in arms:
                for key in ("load_ms","compute_ms","total_ms","rss_kb"):
                    out[arm+"_"+key]=median(x[key] for x in group if x["arm"]==arm)
            summary.append(out)
    if digest(bri)!=sha or any(digest(files[k])!=x["sha256"] for k,x in builds.items()):
        raise ValueError("source or certificate changed")
    return list(builds.values()),rows,summary


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a14-range")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+"a14-range-"))
    print("Results:",run,flush=True)
    cases={}
    builds,queries,summary,errors=[],[],[],[]
    try:
        config=os.getenv("A13_CASES")
        if config:
            cases,sources=load_cases(config)
            source=Path(config).resolve()
        else:
            cases={k:CASES[k] for k in ("imdb_large","foursquare","yelp")}
            source,sources=find_source(root,base_only=True)
        name=os.getenv("A13_DATASET")
        if name:
            cases={name:cases[name]}
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("invalid timeout")
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a14_range",cases=cases,source=str(source),
                  source_sha256=provenance,schedule="owner grouped64",primary_rounds=3,other_rounds=1))
        bins=compile_range(build,run)
        for rotation,(name,(path,eps)) in enumerate(cases.items()):
            case=run/name
            case.mkdir()
            try:
                bb,qq,ss=experiment(root,case,bins,sources[name],path,eps,limit,rotation)
                builds.extend(bb)
                queries.extend(qq)
                summary.extend(ss)
            except Exception as error:
                errors.append(f"{name}: {error}")
            write_table(run/"builds.tsv",builds)
            write_table(run/"queries.tsv",queries)
            write_table(run/"summary.tsv",summary)
    except Exception as error:
        errors.append(str(error))
    finally:
        n=len(cases)
        if not n or (len(builds),len(queries),len(summary))!=(3*n,20*n,4*n):
            errors.append("incomplete A14 matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(summary)//4,full_builds=len(builds)//3*2,
                  replays=len(builds)//3,queries=len(queries),comparisons=len(summary)))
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
