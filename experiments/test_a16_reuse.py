"""Explicit graph and independent byte-budget replay for A16."""
from collections import Counter, defaultdict, OrderedDict
import csv
from fractions import Fraction
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import execute, full_path_rows, write_hin
from run_server_ablation import fields
from run_server_v3a12 import exe
from v3a13_certificate import half_rows
import run_server_a16_reuse as suite


def trace(graph,path):
    rows=half_rows(graph,path)
    explicit=full_path_rows(*graph,path)
    ids={}
    rep=[]
    cls=[]
    for i,row in enumerate(rows):
        if not row or row not in ids:
            ids[row]=len(rep)
            rep.append(i)
        cls.append(ids[row])
    g=len(rep)
    size=Counter(cls)
    factors=[rows[x] for x in rep]
    nb=[{cls[y] for y in explicit[x]} for x in rep]
    volume=Counter(w for row in rows for w in row)
    owner=[min(row,key=lambda w:(-volume[w],w)) if row else float("inf") for row in factors]
    order=sorted(range(g),key=lambda i:(owner[i],i))
    block={v:r//64 for r,v in enumerate(order)}
    index=Counter()
    tile={}
    for v in order:
        tile[v]=(size[v],index[size[v]]//64)
        index[size[v]]+=1
    post=defaultdict(set)
    for i,ws in enumerate(factors):
        for w in ws:
            post[w].add(tile[i])
    cost=[sum(len(post[w]) for w in row) for row in factors]
    z=[len({tile[x] for x in row}) for row in nb]
    pages=[]
    stats=Counter(classes=g,vertices=len(rows))
    distinct=set()
    for start in range(0,g,64):
        touched=defaultdict(list)
        for i in order[start:start+64]:
            for j in nb[i]:
                if i>=j:
                    continue
                stats["class_pairs"]+=1
                stats["common_sum"]+=sum(size[x] for x in nb[i]&nb[j])
                touched[j]
                if factors[i]<=factors[j] or factors[j]<=factors[i]:
                    stats["containment"]+=1
                    continue
                stats["probes"]+=min(z[i],z[j])
                if block[i]==block[j]:
                    stats["local_pairs"]+=1
                else:
                    stats["external_pairs"]+=1
                    touched[j].append(i)
        for p in range(0,len(touched),8):
            page=[]
            for j in sorted(touched)[p:p+8]:
                if touched[j]:
                    page.append((j,touched[j]))
                    distinct.add((start//256,j))
                    stats["right_builds"]+=1
                    stats["right_items"]+=cost[j]
            if page:
                pages.append((start//256,page))
    stats["window_cold_builds"]=len(distinct)
    stats["window_cold_items"]=sum(cost[j] for _,j in distinct)
    outside=[j for w,j in distinct if w!=block[j]//4]
    stats["grouped256_builds"]=len(outside)
    stats["grouped256_items"]=sum(cost[j] for j in outside)
    stats["profile_scan_items"]=sum(cost)
    stats["row_cells"]=sum(z)
    return pages,cost,z,stats


def gaps(pages,cost,z):
    pos={}
    order=OrderedDict()
    hist=defaultdict(Counter)
    intervals=[]
    step=0
    for page_no,(_,page) in enumerate(pages):
        for j,_ in page:
            step+=1
            if j in pos:
                t,q=pos[j]
                span=0
                for i in reversed(order):
                    if i==j:
                        break
                    span+=12*z[i]
                hist[(step-t).bit_length(),span.bit_length()].update(requests=1,items=cost[j],
                                                                    other_bytes_sum=span)
                intervals.append((cost[j],(page_no-q)*12*z[j]))
                order.move_to_end(j)
            else:
                order[j]=1
            pos[j]=step,page_no
    intervals.sort(key=lambda x:Fraction(*x),reverse=True)
    return hist,intervals


def replay(policy,pool,pages,cost,z):
    s=Counter()
    dynamic=policy in ("window4","lru")
    limited=policy.startswith("window4")
    windows=defaultdict(list)
    for w,page in pages:
        windows[w if limited else 0].append(page)
    for k,block in enumerate(windows.values()):
        resident=OrderedDict()
        used=0
        chosen=set()
        if not dynamic:
            freq=Counter(j for page in block for j,_ in page)
            remain=pool
            for j in sorted(freq,key=lambda i:(-Fraction(cost[i]*(freq[i]-1),z[i]),i)):
                if freq[j]>1 and 12*z[j]<=remain:
                    chosen.add(j)
                    remain-=12*z[j]
            s["planned"]+=len(chosen)
        for page in block:
            missing=[]
            for j,sources in page:
                if j not in resident:
                    missing.append(j)
                    continue
                resident.move_to_end(j)
                s.update(hits=1,saved_items=cost[j],hit_pairs=len(sources),hit_words=z[j])
                s["direct_scan_words"]+=sum(z[j] for i in sources if z[i]>=z[j])
                if any(z[i]<z[j] for i in sources):
                    s.update(restore_hits=1,restore_words=z[j],clear_words=z[j])
                else:
                    s["direct_hits"]+=1
            for j in missing:
                slabs=(z[j]+31)//32
                size=388*slabs if dynamic else 12*z[j]
                if size>pool or (not dynamic and j not in chosen):
                    s["bypass"]+=1
                    continue
                while size+used>pool:
                    used-=resident.popitem(last=False)[1]
                    s["evictions"]+=1
                resident[j]=size
                used+=size
                s["peak_payload"]=max(s["peak_payload"],used)
                s.update(inserts=1,insert_words=z[j],slab_allocations=slabs if dynamic else 0)
        if k+1<len(windows):
            s["window_discards"]+=len(resident)
    if dynamic:
        s["list_updates"]=s["hits"]*2+s["inserts"]+s["evictions"]+s["window_discards"]
    return s


def fixture(n):
    rng=random.Random(1600+n)
    links=[(i,w) for i in range(n) for w in rng.sample(range(90),rng.randrange(1,8))]
    return ([n,90],[(0,1,links+links[:3])])


@unittest.skipUnless(os.getenv("A16_BIN"),"requires A16 binaries")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A16_BIN"]).resolve()

    def check(self,graph,path="A-B-A",budgets=None):
        if budgets is None:
            budgets=(16*graph[0][0]+388,16*graph[0][0]+3880,1<<20)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            bri=root/"base.bri"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],root/"b.log")
            execute([exe(self.bins,"diagnose_a16_reuse"),bri,path,root,*budgets],root/"run.log")
            rec=fields(root/"run.log")
            rows=suite.validate(root,rec,budgets)
            pages,cost,z,stats=trace(graph,path)
            for key in (*suite.WORK,"grouped256_builds","grouped256_items","window_cold_builds",
                        "window_cold_items","profile_scan_items","row_cells"):
                self.assertEqual(int(rec[key]),stats[key],key)
            hist,intervals=gaps(pages,cost,z)
            actual={(int(r["gap_bits"]),int(r["other_byte_bits"])):Counter(
                {k:int(r[k]) for k in ("requests","items","other_bytes_sum")})
                for r in suite.read_table(root/"distance.tsv")}
            self.assertEqual(actual,hist)
            for r in rows[1:]:
                expected=replay(r["policy"],r["pool"],pages,cost,z)
                for key in ("hits saved_items direct_hits restore_hits restore_words clear_words "
                            "hit_words hit_pairs direct_scan_words inserts insert_words bypass evictions "
                            "window_discards list_updates slab_allocations planned peak_payload").split():
                    self.assertEqual(r[key],expected[key],(r["policy"],r["budget"],key))
                cap=max(0,len(pages)-1)*r["pool"]
                bound=0
                for value,space in intervals:
                    bound+=value*min(cap,space)//space
                    cap-=min(cap,space)
                    if not cap:
                        break
                self.assertEqual(r["bound_items"],bound)
            return rows

    def test_shapes(self):
        self.check(([6,1],[(0,1,[])]))
        self.check(([18,7,4],[(0,1,[(i,i%7) for i in range(18)]),
                             (1,2,[(i,i%4) for i in range(7)])]),"A-B-C-B-A")
        for n in (64,65,257,395):
            rows=self.check(fixture(n))
        self.assertTrue(any(r["evictions"] for r in rows))
        self.assertTrue(any(r["window_discards"] for r in rows))
        self.assertTrue(any(r["restore_hits"] for r in rows))
        self.assertTrue(any(r["direct_hits"] for r in rows))
        self.assertGreater(rows[-3]["hits"],rows[-4]["hits"])

    @unittest.skipUnless(os.getenv("A16_CSV"),"optional paired batch")
    def test_paired(self):
        from test_v3a5_capacity import paired
        budgets=tuple(k<<10 for k in (32,64,128,256,512))
        count=1+len(suite.POLICIES)*len(budgets)
        records=[]
        for label,graph,eps,mu,path in paired():
            if (eps,mu)==("0.5",5):
                with self.subTest(group=label,case=len(records)//count):
                    rows=self.check(graph,path,budgets)
                    for r in rows:
                        r.update(dataset=label,case=len(records)//count+1)
                        r.pop("simulation_ms")
                    records.extend(rows)
        self.assertEqual(len(records),230*count)
        with Path(os.environ["A16_CSV"]).open("w",encoding="utf8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(records[0]))
            out.writeheader()
            out.writerows(records)

    def test_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            source=root/"old-a14-range-test"
            case=source/"toy"
            case.mkdir(parents=True)
            old=root/"old-majority-test"
            folder=old/"toy"/"index"
            folder.mkdir(parents=True)
            graph=fixture(395)
            write_hin(root/"raw",*graph)
            bri=folder/"base.bri"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],root/"b.log")
            path="A-B-A"
            sha=suite.digest(bri)
            meta=dict(bri=sha,path=path)
            suite.save_json(case/"input.json",meta)
            suite.save_json(source/"status.json",dict(all_passed=True))
            suite.save_json(source/"environment.json",dict(version="a14_range",source=str(old),
                            schedule="owner grouped64",cases={"toy":[path,"0.5"]}))
            prev=root/"old-a13-confirm-test"
            (prev/"toy").mkdir(parents=True)
            suite.save_json(prev/"toy"/"input.json",meta)
            suite.save_json(prev/"status.json",dict(all_passed=True))
            summary=[]
            for width in (64,256):
                log=case/"m5.log" if width==64 else prev/"g256.log"
                execute([exe(self.bins,"a13"),"build",bri,path,5,"owner",case/f"m{width}.a13",
                         0,"grouped",width],log)
                summary.append(dict(dataset="toy",variant=f"grouped{width}",**fields(log)))
            suite.write_table(prev/"summary.tsv",summary)
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=str(root),A16_SOURCE="",A16_DATASET="toy",
                                            A16_BRI="",SOURCE_RUN="")), \
                 patch.object(suite,"compile_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
                run=next(p for p in root.glob("*-a16-reuse-*") if p.is_dir())
                with tarfile.open(str(run)+".tar.gz") as arc:
                    status=json.load(arc.extractfile(run.name+"/status.json"))
                    self.assertTrue(status["all_passed"])
                    self.assertEqual((status["summary_rows"],status["profiles"]),(13,1))
                    self.assertEqual(json.load(arc.extractfile(run.name+"/toy/source.json"))["confirm"],str(prev))
                    for filename in ("toy/reuse.tsv","toy/distance.tsv","summary.tsv","profiles.tsv"):
                        self.assertIn(run.name+"/"+filename,arc.getnames())
                    self.assertFalse(any(x.endswith((".bri",".a13")) for x in arc.getnames()))
                self.assertEqual(suite.digest(bri),sha)
                with self.assertRaisesRegex(ValueError,"matching BRI"):
                    suite.find_bri(source,"toy","bad")
                rec=fields(run/"toy"/"audit.log")
                with self.assertRaisesRegex(ValueError,"distance"):
                    suite.validate(run/"toy",dict(rec,cold_items="999999"))
                execute([exe(self.bins,"diagnose_a16_reuse"),bri,path,run/"toy"],
                        root/"reject.log",reject_message="fresh output")
