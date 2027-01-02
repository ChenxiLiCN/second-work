#!/usr/bin/env python3
"""Read-only A16 grouped64 reuse diagnostic on the BRI used for A14."""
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
                                    save_json,write_table,DEFAULT)
from run_server_ablation import fields

BUDGETS=(16<<20,32<<20,64<<20)
POLICIES=("window4","lru","density","window4_future")
WORK="vertices classes class_pairs common_sum containment local_pairs external_pairs probes right_builds right_items".split()


def source_run(root):
    pinned=os.getenv("A16_SOURCE")
    one=os.getenv("A16_DATASET")
    for run in ([Path(pinned).resolve()] if pinned else sorted(root.glob("*-a14-range-*"),reverse=True)):
        if not (run/"status.json").is_file() or not read_json(run/"status.json").get("all_passed"):
            continue
        env=read_json(run/"environment.json")
        if env["version"]!="a14_range" or env["schedule"]!="owner grouped64":
            continue
        names=(one,) if one else tuple(env["cases"]) if pinned else DEFAULT
        if not names or not all(d in env["cases"] for d in names):
            continue
        if any(d in ("",".","..") or Path(d).name!=d for d in names):
            raise ValueError("invalid case name")
        if all((run/d/"input.json").is_file() and (run/d/"m5.log").is_file() for d in names):
            return run,{d:env["cases"][d][0] for d in names}
    raise FileNotFoundError("Set A16_SOURCE to the successful A14 directory with the original logs")


def compile_probe(build,run):
    jobs=int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("invalid BUILD_JOBS")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release","-DCMAKE_CXX_COMPILER=g++",
             "-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_a16_reuse",
             "a13","bri_build_index"],run/"build.log")
    bins=build/"bin"
    env=dict(os.environ,A16_BIN=str(bins))
    env.pop("A16_CSV",None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a16_reuse.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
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
    if os.getenv("A16_BRI"):
        candidates.insert(0,Path(os.environ["A16_BRI"]))
    for p in dict.fromkeys(candidates):
        if p.is_file() and digest(p)==expected:
            return p.resolve()
    raise ValueError("missing matching BRI for "+name+" (use SOURCE_RUN or A16_DATASET and A16_BRI)")


def read_table(path):
    with path.open(encoding="utf8",newline="") as data:
        return list(csv.DictReader(data,delimiter="\t"))


def validate(case,rec,budgets=BUDGETS):
    rows=read_table(case/"reuse.tsv")
    expected=[("baseline",0)]+[(p,b) for b in budgets for p in POLICIES]
    if [(r["policy"],int(r["budget"])) for r in rows]!=expected:
        raise ValueError("incomplete policy matrix")
    nr,items,g=map(int,(rec["right_builds"],rec["right_items"],rec["classes"]))
    if (int(rec["profile_visits"])!=2*int(rec["class_pairs"])+g
        or int(rec["pages"])!=int(rec["nonempty_pages"])):
        raise ValueError("trace mismatch")
    distance=read_table(case/"distance.tsv")
    for key,baseline,suffix in (("requests",nr,"builds"),("items",items,"items")):
        cold,local,wide=[int(rec[p+suffix]) for p in ("cold_","window_cold_","grouped256_")]
        if (sum(int(r[key]) for r in distance)+cold!=baseline or not cold<=local<=baseline
            or not wide<=local<=wide+int(rec["profile_scan_items" if suffix=="items" else "classes"])):
            raise ValueError("distance or window identity mismatch")
    results=[]
    for raw in rows:
        policy=raw["policy"]
        r={k:int(v) for k,v in raw.items() if k not in ("policy","simulation_ms")}
        dynamic=policy in ("lru","window4")
        directory=0 if policy=="baseline" else g*(16 if dynamic else 8)
        cold="window_cold_" if policy.startswith("window") else "cold_"
        if (min(r.values())<0 or r["directory"]!=directory or r["pool"]+directory!=r["budget"]
            or r["peak_payload"]>r["pool"] or r["saved_items"]>r["bound_items"]
            or r["bound_items"]>items-int(rec["cold_items"])
            or r["saved_items"]>items-int(rec[cold+"items"]) or r["hits"]>nr-int(rec[cold+"builds"])
            or r["hits"]+r["inserts"]+r["bypass"]!=nr
            or r["direct_hits"]+r["restore_hits"]!=r["hits"]
            or r["hit_words"]>r["saved_items"] or r["restore_words"]>r["hit_words"]
            or r["clear_words"]!=r["restore_words"] or r["hit_pairs"]>int(rec["external_pairs"])
            or r["direct_scan_words"]>int(rec["probes"]) or r["evictions"]+r["window_discards"]>r["inserts"]
            or (not dynamic and r["planned"]!=r["inserts"])
            or (dynamic and (r["peak_payload"]%388 or r["slab_allocations"]*32<r["insert_words"]))):
            raise ValueError("inconsistent counters for "+policy)
        # Count logical transfers. The equivalent direct sparse scan replaces
        # ordinary intersection accesses and is shown separately, not charged twice.
        write=12*r["insert_words"]
        restore=r["restore_words"]
        results.append(dict(dataset=case.name,path=rec["path"],policy=policy,**r,
              right_builds=nr,right_items=items,remaining_builds=nr-r["hits"],
              remaining_items=items-r["saved_items"],hit_pct=100*r["hits"]/nr if nr else 0,
              saved_pct=100*r["saved_items"]/items if items else 0,
              saved_posting_bytes=12*r["saved_items"],fill_source_bytes=write,
              cache_write_bytes=write,restore_source_bytes=12*restore,
              restore_write_bytes=8*restore,clear_key_bytes=4*restore,clear_write_bytes=8*restore,
              direct_scan_bytes=12*r["direct_scan_words"],peak_cache_bytes=directory+r["peak_payload"],
              simulation_ms=raw["simulation_ms"]))
    return results


def analyze(root,case,bins,source,path,limit):
    name=case.name
    prior=fields(source/name/"m5.log")
    info=read_json(source/name/"input.json")
    bri=find_bri(source,name,info["bri"])
    if (prior["build_order"]!="grouped" or prior["block_width"]!="64" or prior["layout"]!="owner"
        or prior["maximum"]!="5" or info["path"]!=path):
        raise ValueError("wrong A14 source")
    rec=measured(case/"audit",[exe(bins,"diagnose_a16_reuse"),bri,path,case,*BUDGETS],limit)
    if rec["status"] or rec.get("algorithm")!="a16_reuse":
        raise RuntimeError("diagnosis failed, see audit.log")
    if rec["path"]!=path or any(str(rec[k])!=prior[k] for k in WORK):
        raise ValueError("grouped64 differs from A14")
    confirm=None
    for old in sorted(root.glob("*-a13-confirm-*"),reverse=True):
        if not (old/name/"input.json").is_file() or not (old/"status.json").is_file():
            continue
        meta=read_json(old/name/"input.json")
        if meta.get("path")!=path or meta.get("bri")!=info["bri"] or not read_json(old/"status.json")["all_passed"]:
            continue
        lookup={r["variant"]:r for r in read_table(old/"summary.tsv") if r["dataset"]==name}
        for w in ("64","256"):
            for key in ("builds","items"):
                ref=lookup["grouped"+w]["right_"+key]
                if int(ref)!=int(rec[("right_" if w=="64" else "grouped256_")+key]):
                    raise ValueError("A13 confirmation counts disagree")
        confirm=str(old)
        break
    if digest(bri)!=info["bri"]:
        raise ValueError("input changed")
    save_json(case/"source.json",dict(bri=info["bri"],file=str(bri),path=path,confirm=confirm))
    records=validate(case,rec)
    return records,dict(dataset=name,**rec)


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root=Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build=Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a16-reuse")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+"a16-reuse-"))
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
        save_json(run/"environment.json",dict(version="a16_reuse",cases=list(cases),source=str(source),
                  source_sha256=provenance,budgets=BUDGETS,scope="metadata replay only, no elapsed speedup"))
        bins=compile_probe(build,run)
        for name,path in cases.items():
            case=run/name
            case.mkdir()
            print(f"[{name}] replay grouped64",flush=True)
            try:
                rows,prep=analyze(root,case,bins,source,path,limit)
                records.extend(rows)
                details.append(prep)
                for r in rows[1:]:
                    print(f"  {r['policy']} {r['budget']//1048576} MiB: "
                          f"hits {r['hit_pct']:.2f}% saved postings {r['saved_pct']:.2f}%",flush=True)
            except Exception as err:
                errors.append(f"{name}: {err}")
            write_table(run/"summary.tsv",records)
            write_table(run/"profiles.tsv",details)
    except Exception as err:
        errors.append(str(err))
    finally:
        if not cases or len(records)!=13*len(cases) or len(details)!=len(cases):
            errors.append("incomplete work matrix")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(records)//13,summary_rows=len(records),profiles=len(details)))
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
