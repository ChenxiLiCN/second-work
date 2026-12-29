#!/usr/bin/env python3
"""Fixed no_endpoint A5 execution and A12 structural diagnostics. No A12 timing."""
import csv
import json
import re
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_majority import ROOT,MU,checked,digest,hashes,measured,save_json,write_table
from run_server_majority_diagnosis import CASES,find_source

ARMS=(("fixed","original"),("fixed","force"),("fixed","evict"),("fixed","credit"),
      ("all","original"),("lazy","original"),("lazy","force"),("lazy","evict"),
      ("lazy","credit"),("pending","original"))
COMPARE=("qualify_checks","qualify_predicates","mask_qualify_rejects","qualify_prefix_checks",
         "qualify_prefix_reads","qualify_full_checks","exact_similarity_checks","witness_entries_read",
         "adaptive_streaming_checks","adaptive_streaming_entries","target_vertices")


def exe(bins,name):
    return bins/(name+(".exe" if os.name=="nt" else ""))


def command(bins,arm,index,path,eps,out):
    if arm=="control":
        return [exe(bins,"bri_query_ordered_a5_components"),index,path,eps,MU,out,"no_endpoint"]
    cmd=[exe(bins,"diagnose_v3a12"),index,path,eps,MU,out]
    return cmd+["--tiny-cache"] if arm=="tiny" else cmd


def read_tables(folder):
    results=[]
    for name in ("runs","gates"):
        with (Path(folder)/(name+".tsv")).open(encoding="utf-8") as stream:
            results.append(list(csv.DictReader(stream,delimiter="\t")))
    return results


def validate(base,audit,records,gates):
    budget=int(audit["cache_budget_bytes"])
    if (audit.get("algorithm")!="a12_pressure" or audit.get("all_passed")!="1"
            or budget!=(4096 if base is None else 32<<20)):
        raise ValueError("invalid diagnostic")
    if base is not None:
        if (base.get("algorithm")!="ordered_a5_components" or base["component_arm"]!="no_endpoint"
                or base["cache_budget_mib"]!="32" or base["mu"]!="5" or base["endpoint_accepts"]!="0"
                or base["target_vertices"]!=base["mask_rows1024"]):
            raise ValueError("incorrect baseline")
        for key in COMPARE:
            if base[key]!=audit[key]:
                raise ValueError("unexpected baseline difference: "+key)
    if [(r["schedule"],r["policy"]) for r in records]!=list(ARMS):
        raise ValueError("missing or duplicate arms")
    if [(r["schedule"],r["policy"],r["phase"],int(r["eviction_gate"]),int(r["ratio_gate"]))
            for r in gates]!=[(a,b,c,i,j) for a,b in ARMS for c in ("qualify","post")
                              for i in range(2) for j in range(2)]:
        raise ValueError("gate matrix mismatch")
    data={}
    for raw in records:
        schedule,policy=key=raw["schedule"],raw["policy"]
        r=data[key]={k:int(v) for k,v in raw.items() if k not in ("schedule","policy")}
        if (any(x<0 for x in r.values()) or r["spent"]>r["earned"]
                or r["requests"]!=r["calls"]+r["equal"]+r["memo"]
                or r["hits"]+r["misses"]!=r["activations"]+r["full"]
                or r["peak_cache_bytes"]>budget or r["streams"]>r["full"]):
            raise ValueError("accounting mismatch: "+str(key))
        control=data[schedule,"original"]
        for k in ("requests","qualify_requests","queued","late_check","activations"):
            if r[k]!=control[k]:
                raise ValueError("policy changed schedule: "+k)
        parts=[]
        for item in gates:
            if (item["schedule"],item["policy"])!=key:
                continue
            g={k:int(v) for k,v in item.items() if k not in ("schedule","policy","phase")}
            e,z=g["eviction_gate"],g["ratio_gate"]
            enabled,visits=g["enabled"],g["calls"]
            if (any(v<0 for v in g.values()) or g["resident"]>visits or
                    g["right_hits"]+g["right_misses"]!=g["full"] or
                    g["right_hits"]>g["resident"] or g["right_misses"]>visits-g["resident"] or
                    not g["decided"]<=enabled<=visits or g["full"]+g["decided"]!=visits or
                    (not enabled and g["reads"]) or (not visits and g["first"])):
                raise ValueError("invalid gate bucket")
            if visits and (not 1<=g["first"]<=r["calls"] or
                    (g["first_evictions"]>=1024)!=bool(e) or
                    (g["first_misses"]>g["first_hits"]//4)!=bool(z)):
                raise ValueError("inconsistent gate snapshot")
            if (policy=="force" or (policy=="evict" and e) or (e and z)):
                if enabled!=visits:
                    raise ValueError("prefix missing")
            elif enabled and (policy!="credit" or item["phase"]!="qualify"):
                raise ValueError("unexpected prefix")
            parts.append(g)
        for field,k in (("calls","calls"),("enabled","prefix_calls"),("reads","prefix_reads"),
                        ("stream","stream_entries"),("full","full"),("units","intersection_units")):
            if sum(g[field] for g in parts)!=r[k]:
                raise ValueError("inconsistent total: "+k)
        for field,k in (("reads","qualify_reads"),("full","qualify_full")):
            if sum(g[field] for g in parts[:4])!=r[k]:
                raise ValueError("qualification mismatch")
        blocked=(parts[2],parts[6])
        if (sum(g["generated"] for g in parts)>r["generated"] or
                sum(g["right_hits"] for g in parts)>r["hits"] or
                sum(g["right_misses"] for g in parts)>r["misses"] or
                sum(g["enabled"] for g in parts if not(g["eviction_gate"] and g["ratio_gate"]))!=r["extra"]
                or min((g["first"] for g in (parts[3],parts[7]) if g["calls"]),default=0)!=r["first_pressure"]
                or r["longest_blocked"]>sum(g["calls"] for g in blocked)
                or (policy=="credit" and r["spent"]!=sum(g["reads"] for g in parts[:3]))):
            raise ValueError("pressure totals mismatch")
    fixed=data["fixed","original"]
    for k,tag in (("requests","exact_similarity_checks"),("prefix_reads","witness_entries_read"),
                  ("stream_entries","adaptive_streaming_entries"),("streams","adaptive_streaming_checks"),
                  ("qualify_requests","qualify_predicates"),("qualify_reads","qualify_prefix_reads"),
                  ("qualify_full","qualify_full_checks")):
        if fixed[k]!=int(audit[tag]):
            raise ValueError("fixed mismatch: "+k)
    if base is not None:
        for k,tag in (("hits","adaptive_hits"),("misses","adaptive_misses"),("evictions","adaptive_evictions"),
                      ("activations","activation_calls"),("generated","adaptive_posting_entries"),
                      ("full","adaptive_full_checks"),("intersection_units","adaptive_intersection_units")):
            if fixed[k]!=int(base[tag]):
                raise ValueError("cache mismatch: "+k)
    return data


def summarize(records,gates):
    for row in records:
        cells=[g for g in gates if (g["schedule"],g["policy"])==(row["schedule"],row["policy"])]
        row["blocked_calls"]=sum(int(g["calls"]) for g in cells if g["eviction_gate"]=="1" and g["ratio_gate"]=="0")
        row["pressure_calls"]=sum(int(g["calls"]) for g in cells if g["eviction_gate"]=="1" and g["ratio_gate"]=="1")
        row["right_generated"]=sum(int(g["generated"]) for g in cells)
        for field in ("hits","misses"):
            row["right_"+field]=sum(int(g["right_"+field]) for g in cells)
            row["source_"+field]=int(row[field])-row["right_"+field]
        row["source_generated"]=int(row["generated"])-row["right_generated"]
        row["read_total"]=sum(int(row[k]) for k in ("generated","stream_entries","prefix_reads"))
        own=next(x for x in records if x["schedule"]==row["schedule"] and x["policy"]=="original")
        row["saved_vs_own"]=own["read_total"]-row["read_total"]
        row["saved_vs_fixed"]=records[0]["read_total"]-row["read_total"]


def build_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("positive BUILD_JOBS required")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a12",
             "bri_build_index","bri_build_core_index","bri_query_ordered_a5_components"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A12_BIN_DIR=str(bins))
    env.pop("A12_CPP_CSV",None)
    env.pop("A12_CASES",None)
    with (run/"tests.log").open("w",encoding="utf-8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_server_v3a12.py","-v"],check=True,stdout=log,stderr=subprocess.STDOUT,env=env)
    return bins


def load_cases(filename):
    raw=json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    if not isinstance(raw,dict) or not raw:
        raise ValueError("A12_CASES must be a nonempty object")
    cases,sources={},{}
    for name,item in raw.items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}",name):
            raise ValueError("invalid case name")
        if not isinstance(item,dict) or set(item) not in ({"path","epsilon","index"},{"path","epsilon","raw"}):
            raise ValueError("provide path, epsilon and exactly one of index/raw for "+name)
        path,eps=item["path"],str(item["epsilon"])
        if (not re.fullmatch(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+){2,}",path)
                or path.split("-")!=path.split("-")[::-1] or len(path.split("-"))%2==0
                or not re.fullmatch(r"(?:0\.[0-9]+|1(?:\.0+)?)",eps) or float(eps)<=0):
            raise ValueError("invalid symmetric path or epsilon for "+name)
        kind="raw" if "raw" in item else "index"
        source=(ROOT/item[kind]).resolve()
        if not ((source/"base.txt").is_file() if kind=="raw" else source.is_file()):
            raise ValueError("missing "+kind+" for "+name+": "+str(source))
        cases[name]=(path,eps)
        sources[name]={kind:source,"reference":None}
    return cases,sources


def prepare(bins,case,source,limit):
    if "raw" in source:
        idx=case/"base.bri"
        measurement=measured(case/"index",[exe(bins,"bri_build_index"),source["raw"],idx],limit)
        if measurement["status"]!=0:
            raise RuntimeError("BRI build failed")
    elif source["reference"] is None:
        idx=source["index"]
    else:
        idx=source["index"]/"base.bri"
    sha=digest(idx)
    if source["reference"] is not None and sha!=source["index_hashes"]["base.bri"]:
        raise ValueError("source BRI changed")
    save_json(case/"input.json",dict(bri=sha,size=idx.stat().st_size,
              reference="control_only" if source["reference"] is None else "majority_v1",
              raw_build="raw" in source))
    return idx,sha


def analyze(bins,case,source,path,eps,limit):
    index,index_hash=prepare(bins,case,source,limit)
    reference=source["reference"]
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
                if reference is None:
                    reference=actual
                if actual!=reference:
                    raise ValueError(f"{arm}: cluster or role mismatch")
                if arm=="audit":
                    records,gates=read_tables(tmp)
    finally:
        if digest(index)!=index_hash:
            raise ValueError("BRI changed")
    audit=logs["audit"]
    validate(logs["control"],audit,records,gates)
    summarize(records,gates)
    labels=dict(dataset=case.name,meta_path=path,epsilon=eps,mu=MU)
    trace=dict(labels,**{k:int(audit[k]) for k in audit if k in COMPARE or k in ("base_mask_bytes","incidences")})
    trace["audit_rss_kb"]=int(audit["max_rss_kb"])
    trace["control_rss_kb"]=int(logs["control"]["max_rss_kb"])
    return trace,[dict(labels,**r) for r in records],[dict(labels,**r) for r in gates]


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Run the real-data diagnostic on Linux")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a12-audit")).resolve()
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-a12-audit-")))
    print("Results:",run,flush=True)
    cases={}
    trace,groups,bands,errors=[],[],[],[]
    try:
        custom=os.getenv("A12_CASES")
        if custom:
            cases,sources=load_cases(custom)
            source=Path(custom).resolve()
        else:
            cases=CASES
            source,sources=find_source(root,base_only=True)
        limit=int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("positive LIMIT_SECONDS required")
        print("Case source:",source,flush=True)
        provenance={str(p.relative_to(ROOT)):digest(p) for d in ("src","experiments")
                    for p in (ROOT/d).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"]=digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a12_audit",cases=cases,mu=MU,
            source_run=str(source),source_sha256=provenance,
            reference="control_only" if custom else "majority_v1",scope="Gate audit, not a runtime benchmark"))
        bins=build_probe(build,run)
        for name,(path,eps) in cases.items():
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
            write_table(run/"runs.tsv",groups)
            write_table(run/"gates.tsv",bands)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        if len(trace)!=len(cases) or len(groups)!=len(cases)*len(ARMS) or len(bands)!=len(cases)*8*len(ARMS):
            errors.append(f"Incomplete: {len(trace)} validated datasets")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(trace),validated_rows=len(groups),gate_rows=len(bands)))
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
