#!/usr/bin/env python3
"""Fixed no_endpoint A5 execution and A9 structural diagnostics. No A9 timing."""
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

MODES=("fixed","counts","skip0","ids1","ids2","ids4","ids8","exact",
       "lazy0","lazy4","right4","stream4")
SCOPES=("all","cross")
BANDS=("0","1","2","3-4","5-8","9-16","17-64","65+")
COMPARE=("qualify_checks","qualify_predicates","mask_qualify_rejects","qualify_prefix_checks",
         "qualify_prefix_reads","qualify_full_checks","exact_similarity_checks","witness_entries_read",
         "adaptive_streaming_checks","adaptive_streaming_entries","target_vertices")


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    if arm=="control":
        return [exe(bins,"bri_query_ordered_a5_components"),index,path,eps,MU,out,"no_endpoint"]
    cmd=[exe(bins,"diagnose_v3a9"),index,path,eps,MU,out]
    return cmd+["--zero-cache"] if arm=="zero" else cmd


def read_tables(folder):
    results=[]
    for name in ("replay","distribution"):
        with (Path(folder)/(name+".tsv")).open(encoding="utf-8") as stream:
            results.append(list(csv.DictReader(stream,delimiter="\t")))
    return results


def validate(base,audit,records,distribution):
    zero=base is None
    if (audit.get("algorithm")!="a9_opportunity" or audit.get("all_passed")!="1"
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
    q={key[3:]:int(v) for key,v in audit.items() if key.startswith("a9_")}
    if (any(v<0 for v in q.values()) or q["requests"]!=int(audit["qualify_predicates"])
            or q["prefix_calls"]!=int(audit["qualify_prefix_checks"])
            or q["prefix"]!=int(audit["qualify_prefix_reads"])
            or q["fallback"]!=int(audit["qualify_full_checks"])
            or q["streams"]!=q["stream_complete"]+q["stream_distinct_only"]+q["stream_partial"]
            or q["streams"]!=q["stream_rows"]+q["stream_again"]
            or q["requests"]!=q["single_rows"]+q["repeated_rows"]+q["repeat_requests"]
            or q["stream_distinct_only"]+q["stream_partial"]!=q["first_partial"]+q["repeat_partial"]
            or q["stream_entries"]>int(audit["adaptive_streaming_entries"])
            or q["again_entries"]>q["stream_entries"] or q["stream_hot_entries"]>q["stream_entries"]):
        raise ValueError("invalid qualification reuse totals")
    if [r["band"] for r in distribution]!=list(BANDS):
        raise ValueError("incomplete histograms")
    for key,value in (("posting_length",q["cells"]),("added",q["cells"]),("duplicate",q["cells"]),
                      ("short_side",q["cells"]),("right_rows",int(audit["target_vertices"])),
                      ("right_requests",q["requests"]),("right_fallback",q["fallback"]),
                      ("right_streams",q["streams"]),("right_stream_entries",q["stream_entries"])):
        if sum(int(r[key]) for r in distribution)!=value:
            raise ValueError("distribution mismatch: "+key)
    if [(r["scope"],r["mode"]) for r in records]!=[(s,m) for s in SCOPES for m in MODES]:
        raise ValueError("invalid A9 matrix")
    data={}
    for raw in records:
        scope,mode=raw["scope"],raw["mode"]
        r={k:int(v) for k,v in raw.items() if k not in ("scope","mode")}
        data[scope,mode]=r
        b=data[scope,"fixed"]
        if (any(v<0 for k,v in r.items() if k!="avoided_prefix")
                or r["requests"]!=b["requests"] or not r["initial"]<=r["eligible"]<=r["requests"]
                or r["streams"]>r["fallback"] or r["fallback"]>r["requests"]
                or r["avoided_prefix"]!=b["prefix_reads"]-r["prefix_reads"]
                or r["avoided_fallback"]!=b["fallback"]-r["fallback"]
                or r["avoided_stream_entries"]!=b["stream_entries"]-r["stream_entries"]
                or (mode!="skip0" and r["extra_fallback"])):
            raise ValueError("replay counter mismatch: "+mode)
        if scope=="cross":
            for k in ("requests","eligible","initial","fallback","stream_entries","streams","id_probes"):
                if r[k]>data["all",mode][k]:
                    raise ValueError("cross is not a subset: "+k)
    for key,k in (("requests","requests"),("prefix_reads","prefix"),("fallback","fallback"),
                  ("streams","streams"),("stream_entries","stream_entries")):
        if data["all","fixed"][key]!=q[k]:
            raise ValueError("reconstructed baseline mismatch: "+key)
    for scope in SCOPES:
        for k in ("fallback","streams","stream_entries"):
            chain=[data[scope,mode][k] for mode in ("fixed","counts","ids1","ids2","ids4","ids8","exact")]
            if chain!=sorted(chain,reverse=True):
                raise ValueError("nonmonotonic list refinement")
            warm=[data[scope,mode][k] for mode in ("fixed","right4","lazy4","stream4","ids4")]
            if warm!=sorted(warm,reverse=True):
                raise ValueError("invalid lazy coverage")
        if data[scope,"exact"]["streams"]:
            raise ValueError("unbounded correction missed a streaming case")
    for cap in (1,2,4,8):
        if data["all","ids"+str(cap)]["ids"]>q["cells"]*cap:
            raise ValueError("ID budget exceeded")
    return data


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a9",
             "bri_build_index","bri_build_core_index","bri_query_ordered_a5_components"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A9_BIN_DIR=str(bins))
    env.pop("A9_LOCAL_CSV",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a9.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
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
                    records,distribution=read_tables(tmp)
    finally:
        if digest(index)!=source["index_hashes"]["base.bri"]:
            raise ValueError("BRI changed")
    audit=logs["audit"]
    validate(logs["control"],audit,records,distribution)
    labels=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU)
    trace=dict(labels,**{k:int(audit[k]) for k in audit if k.startswith("a9_") or k in COMPARE})
    trace["audit_rss_kb"]=int(audit["max_rss_kb"])
    trace["control_rss_kb"]=int(logs["control"]["max_rss_kb"])
    return trace,[dict(labels,**r) for r in records],[dict(labels,**r) for r in distribution]


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a9-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a9-audit-")))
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
        save_json(run/"environment.json",dict(version="a9_audit",cases=CASES,mu=MU,
            source_run=str(source),source_sha256=provenance,
            inputs={name:dict(bri=s["index_hashes"]["base.bri"],reference=s["reference"])
                    for name,s in sources.items()},scope="Qualification opportunity on no_endpoint. No A9 speedup."))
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
            write_table(run/"replay.tsv",groups)
            write_table(run/"distribution.tsv",bands)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(trace)!=len(CASES) or len(groups)!=len(CASES)*len(SCOPES)*len(MODES) or len(bands)!=len(CASES)*len(BANDS):
            errors.append(f"Incomplete: {len(trace)} validated datasets")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(trace),validated_rows=len(groups),distribution_rows=len(bands)))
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
