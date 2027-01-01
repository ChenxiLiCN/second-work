#!/usr/bin/env python3
"""Read-only A15 structural census using completed A14 M=5 files."""
from collections import Counter, defaultdict
import csv
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
import time

from run_server_majority import ROOT, checked, digest, measured, save_json, write_table
from run_server_v3a12 import exe

DEFAULT = ("imdb_large", "foursquare", "yelp")
TOTALS = ("n pairs tail_pairs raw_l raw_j raw_jt l j jt x xt star bridges "
          "guaranteed omitted stored common_sum").split()


def read_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def source_run(root):
    override = os.getenv("A15_SOURCE")
    one = os.getenv("A15_DATASET")
    for source in ([Path(override).resolve()] if override else sorted(root.glob("*-a14-range-*"), reverse=True)):
        if not source.is_dir() or not (source/"status.json").is_file():
            continue
        if not read_json(source/"status.json").get("all_passed"):
            continue
        env = read_json(source/"environment.json")
        if env["version"] != "a14_range" or env["schedule"] != "owner grouped64":
            continue
        names = (one,) if one else (tuple(env["cases"]) if override else DEFAULT)
        if not names or not all(name in env["cases"] for name in names):
            continue
        if any(Path(name).name != name or name in ("", ".", "..") for name in names):
            raise ValueError("invalid dataset name")
        if not all((source/name/"m5.a13").is_file() for name in names):
            continue
        with (source/"builds.tsv").open(encoding="utf8",newline="") as data:
            m5 = [r for r in csv.DictReader(data,delimiter="\t") if r["variant"]=="m5" and r["dataset"] in names]
        records = {r["dataset"]:r for r in m5}
        if len(m5)!=len(names) or set(records)!=set(names):
            raise ValueError("invalid A14 manifest")
        for name in names:
            if records[name]["maximum"]!="5" or records[name]["path"]!=env["cases"][name][0]:
                raise ValueError("A14 path or capacity mismatch")
        return source,{name:records[name] for name in names}
    raise FileNotFoundError("Need a successful unpacked server A14 run with m5.a13. "
                            "Set A15_SOURCE to that directory. The small archive has no index.")


def compile_probe(build,run):
    jobs = int(os.getenv("BUILD_JOBS","2"))
    if jobs<1:
        raise ValueError("invalid BUILD_JOBS")
    checked(["cmake","-S",ROOT,"-B",build,"-DCMAKE_BUILD_TYPE=Release",
             "-DCMAKE_CXX_COMPILER=g++","-DBUILD_PSCAN_BASELINE=OFF"],run/"configure.log")
    checked(["cmake","--build",build,"--parallel",jobs,"--target","diagnose_v3a15","a13",
             "bri_build_index"],run/"build.log")
    bins = build/"bin"
    env = dict(os.environ,A15_BIN_DIR=str(bins))
    env.pop("A15_PAIRED_CSV",None)
    with (run/"tests.log").open("w",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s",ROOT/"experiments",
                        "-p","test_a15_groups.py","-v"],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
    return bins


def choose2(n):
    return n*(n-1)//2


def summarize(name,report,rec):
    total = Counter()
    bands = defaultdict(Counter)
    previous = -1
    with report.open(encoding="utf8",newline="") as data:
        for raw in csv.DictReader(data,delimiter="\t"):
            r = {k:int(v) for k,v in raw.items()}
            n,h = r["n"],r["head"]
            t = n-h
            tree = max(0,t-1)
            k = choose2(t)
            if (min(r.values())<0 or r["posting"]<=previous or n<2 or not 1<=h<=min(4,n)
                or r["pairs"]!=choose2(n) or r["tail_pairs"]!=k
                or r["owner_mass"]<n or r["base_mass"]<r["owner_mass"]
                or r["common_sum"]<r["base_mass"]*r["pairs"]+r["j"]
                or r["raw_l"]<r["l"] or (r["raw_l"]-r["l"])%n
                or r["raw_j"]-r["j"]!=(r["raw_l"]-r["l"])//n*r["pairs"]
                or r["raw_jt"]-r["jt"]!=(r["raw_l"]-r["l"])//n*k
                or r["xt"]>min(r["x"],r["jt"],k) or r["x"]>min(r["j"],r["pairs"])
                or r["jt"]>r["j"] or r["star"]>tree or r["bridges"]>r["xt"]
                or r["guaranteed"]!=max(0,k-tree-2*r["jt"])
                or r["omitted"]!=k-r["xt"]-r["star"]-r["bridges"]
                or not r["guaranteed"]<=r["omitted"]<=r["pairs"]-r["stored"]):
                raise ValueError(f"invalid group {name} {r['posting']}")
            previous = r["posting"]
            band = next((label for limit,label in [(5,"2-5"),(16,"6-16"),(64,"17-64"),
                       (256,"65-256"),(1024,"257-1024")] if n<=limit),"1025+")
            counts = Counter({key:r[key] for key in TOTALS})
            counts["groups"] = 1
            # A deliberately conservative scenario, not a runtime prediction.
            take = r["guaranteed"]>r["j"]
            for key in ("groups","pairs","l","j","guaranteed","omitted"):
                counts["gate_"+key] = counts[key] if take else 0
            for agg in (total,bands[band]):
                agg.update(counts)
                agg["max_n"] = max(agg["max_n"],n)
    for k in ["groups","max_n",*TOTALS,"gate_groups","gate_pairs","gate_l","gate_j","gate_guaranteed","gate_omitted"]:
        total.setdefault(k,0)
    m = int(rec["class_pairs"])
    if (total["groups"]!=int(rec["groups"]) or total["n"]+int(rec["singletons"])!=int(rec["classes"])
        or total["stored"]+int(rec["cross_stored"])!=int(rec["stored_edges"])
        or total["pairs"]!=int(rec["inside"]) or m<total["pairs"]+int(rec["cross_stored"])
        or any(total[k]!=int(rec[k]) for k in ("guaranteed","omitted"))):
        raise ValueError("group totals disagree with certificate")
    row = dict(dataset=name,path=rec["path"],classes=int(rec["classes"]),class_pairs=m,
               singletons=int(rec["singletons"]),**total)
    row.update(cross_pairs=m-total["pairs"],remaining=m-total["omitted"],
               gate_remaining=m-total["gate_omitted"],matrix_bytes=int(rec["matrix_bytes"]))
    for key in ("pairs","guaranteed","omitted","gate_omitted"):
        row[key+"_pct"] = 100*total[key]/m if m else 0
    return row,[dict(dataset=name,band=k,**a) for k,a in bands.items()]


def analyze(case,bins,source,manifest,limit):
    cert = source/case.name/"m5.a13"
    sha = digest(cert)
    if sha!=manifest["sha256"] or cert.stat().st_size!=int(manifest["index_bytes"]):
        raise ValueError("source certificate hash or length mismatch")
    save_json(case/"source.json",manifest)
    report = case/"groups.tsv"
    rec = measured(case/"probe",[exe(bins,"diagnose_v3a15"),cert,report],limit)
    if rec["status"] or rec.get("algorithm")!="a15_groups":
        raise RuntimeError("diagnostic failed, see probe.log")
    if any(str(rec[k])!=manifest[k] for k in ("path","maximum","vertices","classes","class_pairs","stored_edges")):
        raise ValueError("certificate differs from A14 counts")
    row,bands = summarize(case.name,report,rec)
    if row["common_sum"]>int(manifest["common_sum"]) or digest(cert)!=sha:
        raise ValueError("bad common sum or modified input")
    row.update(diagnostic_ms=float(rec["diagnostic_ms"]),peak_rss_kb=int(rec["max_rss_kb"]))
    return row,bands


def main():
    if platform.system()!="Linux":
        raise RuntimeError("Use Linux for real data")
    root = Path(os.getenv("RESULT_ROOT",ROOT/"server-results")).resolve()
    build = Path(os.getenv("BUILD_DIR",ROOT/"build-linux-a15-groups")).resolve()
    root.mkdir(parents=True,exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=root,prefix=time.strftime("%Y%m%d-%H%M%S-")+"a15-groups-"))
    print("Results:",run,flush=True)
    summary,bands,errors = [],[],[]
    cases = {}
    try:
        source,cases = source_run(root)
        print("Source:",source,flush=True)
        limit = int(os.getenv("LIMIT_SECONDS","7200"))
        if limit<1:
            raise ValueError("invalid timeout")
        provenance = {str(p.relative_to(ROOT)):digest(p) for folder in ("src","experiments")
                      for p in (ROOT/folder).rglob("*") if p.is_file() and p.suffix in (".cpp",".h",".py")}
        provenance["CMakeLists.txt"] = digest(ROOT/"CMakeLists.txt")
        save_json(run/"environment.json",dict(version="a15_groups",source=str(source),cases=list(cases),
                  source_sha256=provenance,gate="guaranteed > j",scope="structural counts only"))
        bins = compile_probe(build,run)
        for name,manifest in cases.items():
            case = run/name
            case.mkdir()
            print(f"[{name}] checking M=5 and counting groups",flush=True)
            try:
                row,parts = analyze(case,bins,source,manifest,limit)
                summary.append(row)
                bands.extend(parts)
                print(f"[{name}] omitted {row['omitted_pct']:.2f}% of all pairs, "
                      f"conservative gate {row['gate_omitted_pct']:.2f}%",flush=True)
            except Exception as err:
                errors.append(f"{name}: {err}")
            write_table(run/"summary.tsv",summary)
            write_table(run/"bands.tsv",bands)
    except Exception as err:
        errors.append(str(err))
    finally:
        if not cases or len(summary)!=len(cases):
            errors.append("incomplete census")
        save_json(run/"status.json",dict(all_passed=not errors,errors=errors,
                  validated_datasets=len(summary),groups=sum(x["groups"] for x in summary)))
        archive = Path(str(run)+".tar.gz")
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
