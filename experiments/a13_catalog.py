#!/usr/bin/env python3
"""A13 schema-selected view catalog; never requires a workload at build time."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from run_server_ablation import digest


def filename(path):
    return hashlib.sha256(path.encode("utf-8")).hexdigest()+".a13"


def build(binary,bri,folder,maximum,pair_limit):
    if maximum<2 or pair_limit<0:
        raise ValueError("invalid M or pair limit")
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("choose an empty catalog directory")
    folder.mkdir(exist_ok=True,parents=True)
    source=bri.resolve(strict=True)
    signature=digest(source)
    listing=subprocess.check_output([binary,"plan",source],text=True)
    catalog=dict(version=1,source=str(source),sha256=signature,maximum=maximum,
                 pair_limit=pair_limit,views={})
    for line in listing.splitlines():
        path,work=line.split("\t")
        if path in catalog["views"]:
            raise ValueError("ambiguous path: "+path)
        target=folder/filename(path)
        print("Preparing",path,flush=True)
        run=subprocess.run([binary,"build",source,path,str(maximum),"owner",target,str(pair_limit)],
                           text=True,capture_output=True)
        record=dict(reach=int(work))
        if run.returncode:
            if run.stderr.strip()!="class pair limit exceeded" or not pair_limit:
                raise RuntimeError(run.stderr)
            record["status"]="over_budget"
        else:
            record.update(status="ready",sha256=digest(target),bytes=target.stat().st_size)
        catalog["views"][path]=record
    if digest(source)!=signature:
        raise ValueError("BRI changed during build")
    temp=folder/"catalog.partial"
    temp.write_text(json.dumps(catalog,indent=2),encoding="utf8")
    temp.rename(folder/"catalog.json")
    return catalog


def query(binary,folder,path,epsilon,mu,out):
    catalog=json.loads((folder/"catalog.json").read_text(encoding="utf8"))
    if catalog["version"]!=1:
        raise ValueError("unsupported catalog")
    record=catalog["views"].get(path,{})
    hit=record.get("status")=="ready" and mu<=catalog["maximum"]
    target=folder/filename(path)
    if hit:
        if digest(target)!=record["sha256"]:
            raise ValueError("view does not match catalog")
        command=[binary,"query",target,path,epsilon,str(mu),out]
    else:
        bri=Path(catalog["source"])
        if digest(bri)!=catalog["sha256"]:
            raise ValueError("BRI does not match catalog")
        # Never route a miss through a stray certificate.
        absent=folder/"missing.a13"
        if absent.exists():
            raise ValueError("unexpected placeholder file")
        command=[binary,"query",absent,path,epsilon,str(mu),out,bri]
    return subprocess.check_output(command,text=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,required=True)
    sub=p.add_subparsers(dest="action",required=True)
    b=sub.add_parser("build")
    b.add_argument("bri",type=Path)
    b.add_argument("folder",type=Path)
    b.add_argument("--maximum",type=int,default=5)
    b.add_argument("--pair-limit",type=int,default=0)
    q=sub.add_parser("query")
    q.add_argument("folder",type=Path)
    q.add_argument("path")
    q.add_argument("epsilon")
    q.add_argument("mu",type=int)
    q.add_argument("out",type=Path)
    a=p.parse_args()
    binary=a.binary.resolve(strict=True)
    if a.action=="build":
        data=build(binary,a.bri,a.folder,a.maximum,a.pair_limit)
        print("Ready views:",sum(v["status"]=="ready" for v in data["views"].values()))
    else:
        print(query(binary,a.folder,a.path,a.epsilon,a.mu,a.out),end="")


if __name__=="__main__":
    main()
