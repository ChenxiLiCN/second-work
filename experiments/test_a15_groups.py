"""Compare the A15 diagnostic with the explicit graph and A15 proof model."""
from collections import Counter,defaultdict
import csv
from itertools import combinations
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import execute,full_path_rows,write_hin
from run_server_ablation import fields
from run_server_v3a12 import exe
from test_v3a14_range import read_local
from test_v3a15_group_proof import candidates
from v3a13_certificate import half_rows
import run_server_a15_groups as suite


def star_group(n):
    return ([2*n,n+1],[(0,1,[(i,0) for i in range(n)]+[(i,i%n+1) for i in range(2*n)])])


def explicit(graph,path,cert):
    idx,degree=read_local(cert)
    weights=list(map(len,idx.members))
    full=full_path_rows(*graph,path)
    cls={v:i for i,vertices in enumerate(idx.members) for v in vertices}
    nb=[{cls[x] for x in full[group[0]]} for group in idx.members]
    posts=defaultdict(set)
    for v,row in enumerate(half_rows(graph,path)):
        for w in row:
            posts[w].add(cls[v])
    def mass(keys):
        return sum(weights[i] for i in keys)
    # Determine owners independently before removing singleton postings.
    owners={}
    for w in sorted(posts):
        for i in posts[w]:
            if i not in owners or mass(posts[w])>mass(posts[owners[i]]):
                owners[i]=w
    retained=[w for w in sorted(posts) if len(posts[w])>1]
    output=[]
    for posting,w in enumerate(retained):
        group=sorted(i for i in posts[w] if owners[i]==w)
        n=len(group)
        if n<2:
            continue
        order=sorted(group,key=lambda i:(degree[i],-i))
        head=0
        while head<n and mass(order[:head])<4:
            head+=1
        tail=set(order[head:])
        base=set.intersection(*(nb[i] for i in group))
        r=Counter(posting=posting,n=n,head=head,owner_mass=mass(posts[w]),base_mass=mass(base),
                  pairs=suite.choose2(n),tail_pairs=suite.choose2(n-head))
        r["stored"]=sum(i in group and j in group for _,i,j in idx.edges)
        for i in group:
            r["raw_l"]+=len(nb[i]-posts[w])
            r["l"]+=len(nb[i]-base)
        exceptions={}
        for u,v in combinations(range(n),2):
            i,j=group[u],group[v]
            inter=nb[i]&nb[j]
            r["common_sum"]+=mass(inter)
            raw=len(inter-posts[w])
            count=len(inter-base)
            r["raw_j"]+=raw
            r["j"]+=count
            r["x"]+=int(count>0)
            if i in tail and j in tail:
                r["raw_jt"]+=raw
                r["jt"]+=count
                r["xt"]+=int(count>0)
            if count:
                exceptions[u,v]=count
        keep=candidates(n,5,exceptions,[weights[i] for i in group],[degree[i] for i in group])
        r["omitted"]=r["pairs"]-len(keep)
        output.append(r)
    return output


@unittest.skipUnless(os.getenv("A15_BIN_DIR"),"requires A15 binaries")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A15_BIN_DIR"]).resolve()

    def build(self,root,graph,path):
        bri=root/"base.bri"
        cert=root/"m5.a13"
        write_hin(root/"raw",*graph)
        log=root/"build.log"
        execute([exe(self.bins,"bri_build_index"),root/"raw",bri],log)
        execute([exe(self.bins,"a13"),"build",bri,path,5,"owner",cert,0,"grouped",64],log)
        rec=fields(log)
        return cert,dict(dataset="toy",variant="m5",path=path,sha256=suite.digest(cert),**rec)

    def check(self,graph,path="A-B-A"):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cert,manifest=self.build(root,graph,path)
            report=root/"groups.tsv"
            log=root/"probe.log"
            execute([exe(self.bins,"diagnose_v3a15"),cert,report],log)
            rec=fields(log)
            self.assertEqual(rec["class_pairs"],manifest["class_pairs"])
            self.assertEqual(suite.digest(cert),manifest["sha256"])
            row,_=suite.summarize("toy",report,rec)
            with report.open(newline="") as f:
                actual=list(csv.DictReader(f,delimiter="\t"))
            ref=explicit(graph,path,cert)
            self.assertEqual(len(actual),len(ref))
            for a,r in zip(actual,ref):
                for key in set(a)-{"star","bridges","guaranteed"}:
                    self.assertEqual(int(a[key]),r[key],(key,a,r))
            return row

    def test_shapes(self):
        self.assertEqual(self.check(([7,1],[(0,1,[])]))["class_pairs"],0)
        row=self.check(star_group(75))
        self.assertEqual(row["omitted"],suite.choose2(71)-70)
        # A second full witness and external common vertices, with different
        # private signatures. Force both a universal correction and exceptions.
        edges=[(i,0) for i in range(10)]+[(i,i+1) for i in range(10)]
        edges+=[(10,i+1) for i in range(10)]+[(11,i+1) for i in (0,1,3,5)]
        row=self.check(([12,11],[(0,1,edges+edges[:3])]))
        self.assertGreater(row["raw_j"],row["j"])
        self.assertGreater(row["x"],0)
        self.check(([8,6,3],[(0,1,[(v,v%6) for v in range(8)]),(1,2,[(i,i%3) for i in range(6)])]),
                   "A-B-C-B-A")

    @unittest.skipUnless(os.getenv("A15_PAIRED_CSV"),"optional local paired batch")
    def test_paired(self):
        from test_v3a5_capacity import paired
        records=[]
        for label,graph,eps,mu,path in paired():
            if (eps,mu)==("0.5",5):
                with self.subTest(label=label,case=len(records)):
                    row=self.check(graph,path)
                    row.update(dataset=label,case=len(records)+1)
                    records.append(row)
        self.assertEqual(len(records),230)
        with Path(os.environ["A15_PAIRED_CSV"]).open("w",encoding="utf8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(records[0]))
            out.writeheader()
            out.writerows(records)

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"prior-a14-range-local"
            (source/"toy").mkdir(parents=True)
            cert,manifest=self.build(source/"toy",star_group(15),"A-B-A")
            suite.save_json(source/"status.json",dict(all_passed=True))
            suite.save_json(source/"environment.json",dict(version="a14_range",schedule="owner grouped64",
                            cases={"toy":["A-B-A","0.5"]}))
            suite.write_table(source/"builds.tsv",[manifest])
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A15_SOURCE="",A15_DATASET="toy")), \
                 patch.object(suite,"compile_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
                run=next(p for p in root.glob("*-a15-groups-*") if p.is_dir())
                with tarfile.open(str(run)+".tar.gz") as arc:
                    info=json.load(arc.extractfile(run.name+"/status.json"))
                    self.assertTrue(info["all_passed"])
                    self.assertEqual(info["validated_datasets"],1)
                    self.assertIn(run.name+"/toy/groups.tsv",arc.getnames())
                    self.assertFalse(any(p.endswith((".a13",".bri")) for p in arc.getnames()))
                self.assertEqual(suite.digest(cert),manifest["sha256"])
                bad=dict(manifest,sha256="wrong")
                with self.assertRaisesRegex(ValueError,"hash"):
                    suite.analyze(run/"toy",self.bins,source,bad,30)
                with patch.dict(os.environ,dict(A15_SOURCE=str(source),A15_DATASET="")):
                    self.assertEqual(suite.source_run(root)[0],source.resolve())
                original=cert.read_bytes()
                broken=root/"broken.a13"
                broken.write_bytes(original[:-1]+bytes([original[-1]^1]))
                execute([exe(self.bins,"diagnose_v3a15"),broken,root/"bad.tsv"],
                        root/"bad.log",reject_message="checksum")
