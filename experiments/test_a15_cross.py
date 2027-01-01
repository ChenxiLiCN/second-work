"""Independent explicit-neighborhood replay for all seven A15 work rows."""
from collections import Counter, defaultdict
from itertools import combinations
import csv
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
from v3a13_certificate import half_rows
from test_v3a14_range import read_local
from test_v3a15_group_proof import candidates
import run_server_a15_cross as suite


def edge(i,j):
    return min(i,j),max(i,j)


def oracle(graph,path,cert):
    obj,d=read_local(cert)
    n=len(d)
    size=list(map(len,obj.members))
    cls={v:i for i,members in enumerate(obj.members) for v in members}
    full=full_path_rows(*graph,path)
    nb=[{cls[x] for x in full[vs[0]]} for vs in obj.members]
    half=half_rows(graph,path)
    factors=[half[vs[0]] for vs in obj.members]
    posts=defaultdict(set)
    for i,row in enumerate(factors):
        for w in row:
            posts[w].add(i)
    def mass(xs):
        return sum(size[i] for i in xs)
    volume={w:mass(p) for w,p in posts.items()}
    owner=[min(r,key=lambda w:(-volume[w],w)) if r else float("inf") for r in factors]
    order=sorted(range(n),key=lambda i:(owner[i],i))
    block={i:k//64 for k,i in enumerate(order)}
    tile={}
    for i in sorted(order,key=lambda i:size[i]):
        if not tile or size[i]!=prev or offset==64:
            word=0 if not tile else word+1
            offset=0
        prev=size[i]
        tile[i]=word
        offset+=1
    cells=[len({tile[j] for j in row}) for row in nb]
    lengths={w:len({tile[j] for j in p}) for w,p in posts.items()}
    cost=[sum(lengths[w] for w in r) for r in factors]
    groups=defaultdict(set)
    for i in range(n):
        if factors[i]:
            groups[owner[i]].add(i)
    decisions={}
    cover=Counter()
    for w,G in groups.items():
        if len(G)<2:
            continue
        big=len(G)>64
        P=posts[w]
        F=P-G
        cover[big,1]+=len(G)*(len(G)-1)//2
        cover[big,2]+=len(G)*len(F)
        members=sorted(G)
        common=set.intersection(*(nb[i] for i in G))
        extra={(u,v):1 for u,v in combinations(range(len(G)),2)
               if (nb[members[u]]&nb[members[v]])-common}
        keep=candidates(len(G),5,extra,[size[i] for i in members],[d[i] for i in members])
        for u,v in combinations(range(len(G)),2):
            if (u,v) not in extra:
                decisions[members[u],members[v]]=(1,big,(u,v) not in keep)
        def rank(i):
            return d[i],-i
        tail=sorted(G,key=rank)
        head=0
        while tail and head<4:
            head+=size[tail.pop(0)]
        stars=[]
        while tail:
            p=tail[0]
            star=[p]+[i for i in tail[1:] if nb[i]&nb[p]==common]
            stars.append(star)
            tail=[i for i in tail if i not in star]
        for j in F:
            outside=nb[j]-P
            # Exact membership in the majority pattern, computed pointwise.
            dense={x for x in outside if len(nb[x]&G)*2>len(G)}
            zero=set()
            for i in G:
                h=nb[i]&outside
                if not h:
                    zero.add(i)
                    decisions[edge(i,j)]=(2,big,False)
                elif h==dense:
                    decisions[edge(i,j)]=(3,big,False)
            for star in stars:
                if rank(star[0])<rank(j):
                    for i in [i for i in star if i in zero][1:]:
                        decisions[edge(i,j)]=(2,big,True)
    rows=[]
    for scope,stage in [("base",0)]+[(s,k) for s in ("large","all") for k in (1,2,3)]:
        r=Counter()
        r["covered"]=sum(v for (big,k),v in cover.items() if k<=stage and (big or scope=="all"))
        demanded=set()
        cleared=set()
        for i,row in enumerate(nb):
            for j in row:
                if j<=i:
                    continue
                contained=factors[i]<=factors[j] or factors[j]<=factors[i]
                k,big,omit=decisions.get((i,j),(4,False,False))
                r["submissions"]+=1
                if k<=stage and (big or scope=="all"):
                    r["resolved"]+=1
                    r["omitted"]+=omit
                    r["submissions"]-=omit
                    r["contained_overlap"]+=contained
                    if block[i]!=block[j] and not contained:
                        cleared.add((block[i],j))
                elif not contained:
                    r["probes"]+=min(cells[i],cells[j])
                    if block[i]==block[j]:
                        r["local_pairs"]+=1
                    else:
                        r["external_pairs"]+=1
                        demanded.add((block[i],j))
        r["right_builds"]=len(demanded)
        r["right_items"]=sum(cost[j] for _,j in demanded)
        r["partial_builds"]=len(cleared&demanded)
        r["partial_items"]=sum(cost[j] for _,j in cleared&demanded)
        rows.append(r)
    return rows


def example(n):
    # Two fringe vertices straddle the group in ID order. An exterior
    # neighbor is adjacent to a strict majority, and to only one fringe vertex.
    edges=[(i,0) for i in range(n+2)]
    edges+=[(i,1) for i in [0,n+1,*range(n+3,3*n+5)]]
    edges+=[(i,2) for i in [0,n+2,*range(1,n//2+2)]]
    edges+=[(i,i+3) for i in range(3*n+5)]
    return ([3*n+5,3*n+8],[(0,1,edges+edges[:2])])


@unittest.skipUnless(os.getenv("A15_CROSS_BIN"),"requires A15 cross binaries")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A15_CROSS_BIN"]).resolve()

    def build(self,root,graph,path):
        bri=root/"base.bri"
        cert=root/"m5.a13"
        write_hin(root/"raw",*graph)
        execute([exe(self.bins,"bri_build_index"),root/"raw",bri],root/"base.log")
        execute([exe(self.bins,"a13"),"build",bri,path,5,"owner",cert,0,"grouped",64],root/"m5.log")
        return bri,cert

    def check(self,graph,path="A-B-A"):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            bri,cert=self.build(root,graph,path)
            report=root/"work.tsv"
            execute([exe(self.bins,"diagnose_a15_cross"),bri,path,cert,report],root/"audit.log")
            rec=fields(root/"audit.log")
            old=fields(root/"m5.log")
            for key in (*suite.WORK,"containment","class_pairs","common_sum","stored_edges"):
                self.assertEqual(rec[key],old[key])
            rows=suite.validate("test",report,rec)
            for r,want in zip(rows,oracle(graph,path,cert)):
                for key in (*suite.WORK,"covered","contained_overlap","resolved","omitted","submissions",
                            "partial_builds","partial_items"):
                    self.assertEqual(r[key],want[key],(key,r,want))
            return rows

    def test_shapes(self):
        self.check(([6,1],[(0,1,[])]))
        self.check(([12,7,3],[(0,1,[(i,i%7) for i in range(12)]),(1,2,[(i,i%3) for i in range(7)])]),
                   "A-B-C-B-A")
        for n in (63,64,65,130):
            rows=self.check(example(n))
            self.assertGreater(rows[-1]["resolved"],rows[-2]["resolved"])
            self.assertGreater(rows[-2]["omitted"],rows[-3]["omitted"])
            if n>64:
                self.assertGreater(rows[3]["resolved"],rows[2]["resolved"])
                self.assertGreater(rows[3]["saved_right_builds"],0)

    @unittest.skipUnless(os.getenv("A15_CROSS_CSV"),"optional paired batch")
    def test_paired(self):
        from test_v3a5_capacity import paired
        results=[]
        for group,graph,eps,mu,path in paired():
            if (eps,mu)==("0.5",5):
                with self.subTest(group=group,case=len(results)//7):
                    rows=self.check(graph,path)
                    for r in rows:
                        r.update(dataset=group,case=len(results)//7+1)
                    results.extend(rows)
        self.assertEqual(len(results),230*7)
        with Path(os.environ["A15_CROSS_CSV"]).open("w",encoding="utf8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(results[0]))
            out.writeheader()
            out.writerows(results)

    def test_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            source=root/"prior-a14-range-local"
            case=source/"toy"
            case.mkdir(parents=True)
            path="A-B-A"
            bri,cert=self.build(case,example(65),path)
            refs=fields(case/"m5.log")
            info=dict(dataset="toy",path=path,variant="m5",sha256=suite.digest(cert),**refs)
            suite.save_json(case/"input.json",dict(path=path,bri=suite.digest(bri)))
            suite.save_json(source/"status.json",dict(all_passed=True))
            suite.save_json(source/"environment.json",dict(version="a14_range",source=str(root),
                            schedule="owner grouped64",cases={"toy":[path,"0.5"]}))
            suite.write_table(source/"builds.tsv",[info])
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=str(root),A15_SOURCE="",A15_DATASET="toy",
                                            A15_BRI="",SOURCE_RUN="")), \
                 patch.object(suite,"compile_probe",return_value=self.bins), \
                 patch.object(suite,"measured",measure):
                self.assertEqual(suite.main(),0)
                run=next(p for p in root.glob("*-a15-cross-*") if p.is_dir())
                with tarfile.open(str(run)+".tar.gz") as arc:
                    status=json.load(arc.extractfile(run.name+"/status.json"))
                    self.assertTrue(status["all_passed"])
                    self.assertEqual((status["summary_rows"],status["prep_rows"]),(7,2))
                    for name in ("toy/work.tsv","summary.tsv","preparation.tsv"):
                        self.assertIn(run.name+"/"+name,arc.getnames())
                    self.assertFalse(any(x.endswith((".bri",".a13")) for x in arc.getnames()))
                with self.assertRaisesRegex(ValueError,"matching BRI"):
                    suite.find_bri(source,"toy","wrong")
                with self.assertRaisesRegex(ValueError,"certificate"):
                    suite.analyze(run/"toy",self.bins,source,dict(info,sha256="bad"),30)
                rec=fields(run/"toy"/"audit.log")
                with self.assertRaisesRegex(ValueError,"baseline"):
                    suite.validate("toy",run/"toy"/"work.tsv",dict(rec,right_items="9999999"))
                # Historical BRI lookup through the source recorded by A14.
                folder=root/"toy"/"index"
                folder.mkdir(parents=True)
                other=folder/"base.bri"
                other.write_bytes(bri.read_bytes())
                source2=root/"historical"
                source2.mkdir()
                suite.save_json(source2/"environment.json",dict(source=str(root)))
                self.assertEqual(suite.find_bri(source2,"toy",suite.digest(other)),other)
                execute([exe(self.bins,"diagnose_a15_cross"),bri,"wrong",cert,root/"reject.tsv"],
                        root/"reject.log",reject_message="wrong certificate")
