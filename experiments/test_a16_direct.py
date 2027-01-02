"""Actual A16 builds vs original certificates, queries and a set-based planner."""
from collections import Counter,defaultdict
import csv
from fractions import Fraction
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import run_server_a13_full as full
import run_server_a16_direct as suite

from audit_semantics import (execute,full_path_rows,write_hin,read_result,read_roles,
                             reference,cluster_part)
from run_server_ablation import fields
from run_server_v3a12 import exe
from test_a16_reuse import fixture,trace
from test_v3a14_range import read_local

MODES=("off","cache32","cache16","adaptive","rank","benefit")


def command(app,bri,path,target,mode,budget):
    return [app,"build",bri,path,5,"owner",target,0,"grouped",64]+([] if mode=="off" else [mode,budget])


def check_plan(graph,path,budget):
    pages,cost,z,_=trace(graph,path)
    q=defaultdict(list)
    for _,page in pages:
        for j,sources in page:
            q[j].append(sum(z[i] for i in sources if z[i]<z[j]))
    def benefit(j):
        return Fraction((len(q[j])-1)*cost[j],z[j])
    remaining=budget-8*len(z)
    result=defaultdict(int)
    fp=14695981039346656037
    chosen=set()
    for j in sorted(q,key=lambda j:(-benefit(j),j)):
        if len(q[j])>1 and 12*z[j]<=remaining:
            remaining-=12*z[j]
            chosen.add(j)
    for j in sorted(chosen):
        fp=((fp^j)*1099511628211)%(1<<64)
        result["cache_hits"]+=len(q[j])-1
        result["saved_items"]+=(len(q[j])-1)*cost[j]
        result["insert_words"]+=z[j]
        result["short_probes"]+=sum(q[j][1:])
        result["original_restore_words"]+=sum(z[j] for t in q[j][1:] if t)
        result["direct_hits"]+=q[j][1:].count(0)
    return dict(result,cache_rows=len(chosen),cache_selection=fp),q,cost,z


def check_adjusted(q,cost,z,domain,budget):
    # Compare incremental and standalone density with exact fractions.
    # In particular a compact row may fit even if a directory does not.
    spare=budget-8*len(z)-2*domain
    extra=8*((domain+47)//48)+4
    offers=[]
    for j,requests in q.items():
        gain=12*cost[j]*(len(requests)-1)-22*z[j]
        penalties=[min(28*z[j],4*(z[j]+x),2*z[j].bit_length()*x) for x in requests[1:]]
        simple=gain-sum(penalties)
        ranked=gain-extra-sum(min(p,8*x) for p,x in zip(penalties,requests[1:]))
        size=10*z[j]
        if simple>0:
            offers.append((-Fraction(simple,size),0,j,size))
        if ranked>max(0,simple):
            if Fraction(ranked,size+extra)>Fraction(simple,size):
                offers.append((-Fraction(ranked,size+extra),1,j,size+extra))
            else:
                offers.append((-Fraction(ranked-simple,extra),2,j,extra))
    chosen={}
    for score,kind,j,size in sorted(offers,key=lambda x:(x[0],x[1]!=0,x[2])):
        if size<=spare and ((kind==2 and chosen.get(j)==0) or (kind!=2 and j not in chosen)):
            chosen[j]=kind
            spare-=size
    fp=14695981039346656037
    for j in sorted(chosen):
        fp=((fp^j)*1099511628211)%(1<<64)
    return dict(cache_rows=len(chosen),rank_rows=sum(x>0 for x in chosen.values()),
                cache_selection=fp,cache_bytes=budget-spare,
                cache_hits=sum(len(q[j])-1 for j in chosen),
                saved_items=sum(cost[j]*(len(q[j])-1) for j in chosen))


@unittest.skipUnless(os.getenv("A16_DIRECT_BIN"),"requires A16 direct binaries")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A16_DIRECT_BIN"]).resolve()
        self.app=exe(self.bins,"a13")

    def check(self,graph,path="A-B-A",budget=64<<20,query=False):
        expected,requests,cost,z=check_plan(graph,path,budget)
        result=[]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            bri=root/"base.bri"
            log=root/"check.log"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],log)
            if query:
                full=full_path_rows(*graph,path)
            for mode in MODES:
                target=root/(mode+".a13")
                execute(command(self.app,bri,path,target,mode,budget),log)
                r=fields(log)
                if mode=="off":
                    reference_file=target.read_bytes()
                    ref=r
                    source,_=read_local(target)
                    counts=Counter(map(len,source.members))
                    domain=sum((n+63)//64 for n in counts.values())
                    adjusted=check_adjusted(requests,cost,z,domain,budget)
                else:
                    self.assertEqual(target.read_bytes(),reference_file,mode)
                    for k in ("common_sum","probes","class_pairs","stored_edges","containment"):
                        self.assertEqual(r[k],ref[k])
                    for name,hit in (("right_items","saved_items"),("right_builds","cache_hits")):
                        self.assertEqual(int(r[name])+int(r[hit]),int(ref[name]))
                    goal=adjusted if mode=="benefit" else expected
                    for key,value in goal.items():
                        self.assertEqual(int(r[key]),value,(mode,key))
                    self.assertLessEqual(int(r["cache_bytes"]),budget)
                    if mode in ("cache32","cache16"):
                        self.assertEqual(r["original_restore_words"],r["restore_words"])
                if query:
                    for mu,eps in ((5,"0.5"),(6,"0.9")):
                        action="query" if mu==5 else "query-plus"
                        execute([self.app,action,target,path,eps,mu,root],log)
                        truth=reference(full,eps,mu)
                        self.assertEqual(read_result(root/f"result-{eps}-{mu}.txt",len(full)),cluster_part(truth))
                        roles=read_roles(root/f"roles-{eps}-{mu}.txt",len(full))
                        self.assertEqual(roles["roles"],truth["roles"])
                        self.assertEqual(roles["memberships"],truth["memberships"])
                result.append({k:int(r.get(k,0)) for k in
                    ("class_pairs","probes","right_items","cache_hits","insert_words","saved_items",
                     "original_restore_words","restore_words","locator_words","cache_rows","rank_rows",
                     "direct_hits","locator_hits","restore_hits","binary_hits","index_hits","short_probes")})
        return result

    def test_routes(self):
        self.check(([5,1],[(0,1,[])]),query=True)
        self.check(([18,7,4],[(0,1,[(i,i%7) for i in range(18)]),
                             (1,2,[(i,i%4) for i in range(7)])]),"A-B-C-B-A",query=True)
        rows=self.check(fixture(395),query=True)
        for key in ("locator_hits","restore_hits","binary_hits","direct_hits"):
            self.assertGreater(rows[3][key],0)
        self.assertGreater(rows[4]["index_hits"],0)
        self.assertLess(rows[5]["cache_rows"],rows[1]["cache_rows"])
        mixed=self.check(fixture(1200),budget=1<<16)
        self.assertGreater(mixed[4]["index_hits"],0)
        self.assertGreater(mixed[5]["index_hits"],0)
        # One high-ID right row spans more than 48 words. Every leaf has
        # a private witness so the existing containment shortcut cannot fire.
        n=3200
        graph=([n+1,2*n],[(0,1,[(i,i) for i in range(n)]+[(n,i) for i in range(n)]
                                 +[(i,i+n) for i in range(n)])])
        wide=self.check(graph)
        self.assertGreater(wide[4]["index_hits"],0)
        self.assertGreater(wide[4]["insert_words"],48)

    @unittest.skipUnless(os.getenv("A16_DIRECT_CSV"),"optional full paired batch")
    def test_paired(self):
        from test_v3a5_capacity import paired
        records=[]
        for label,graph,eps,mu,path in paired():
            if (eps,mu)==("0.5",5):
                k=len(records)//len(MODES)+1
                with self.subTest(group=label,case=k):
                    for mode,r in zip(MODES,self.check(graph,path,budget=32768)):
                        records.append(dict(dataset=label,case=k,mode=mode,**r))
        self.assertEqual(len(records),230*len(MODES))
        with Path(os.environ["A16_DIRECT_CSV"]).open("w",encoding="utf8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(records[0]))
            out.writeheader()
            out.writerows(records)

    def test_server(self):
        for rotation in range(6):
            for mode in MODES:
                self.assertEqual(sorted(suite.schedule(k,rotation).index(mode)//2 for k in range(3)),[0,1,2])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            source=root/"prior-a14-range-local"
            case=source/"toy"
            case.mkdir(parents=True)
            write_hin(root/"raw",*fixture(395))
            bri=case/"base.bri"
            log=root/"check.log"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],log)
            path="A-B-A"
            cert=case/"m5.a13"
            execute(command(self.app,bri,path,cert,"off",suite.BUDGET),case/"m5.log")
            suite.save_json(source/"status.json",dict(all_passed=True))
            suite.save_json(source/"environment.json",dict(version="a14_range",source=str(root),
                            schedule="owner grouped64",cases={"toy":[path,"0.5"]}))
            info=dict(path=path,bri=suite.digest(bri))
            suite.save_json(case/"input.json",info)
            suite.write_table(source/"builds.tsv",[dict(dataset="toy",variant="m5",path=path,
                                                         sha256=suite.digest(cert))])
            q=[]
            for mu in (5,6):
                execute([self.app,"query" if mu==5 else "query-plus",cert,path,"0.5",mu,root],log)
                h=suite.hashes(root,"0.5",mu)
                q.append(dict(dataset="toy",arm="a5",path=path,epsilon="0.5",mu=mu,
                              result_sha256=h["result"],roles_sha256=h["roles"]))
            suite.write_table(source/"queries.tsv",q)
            replay=root/"prior-a16-reuse-local"
            (replay/"toy").mkdir(parents=True)
            suite.save_json(replay/"status.json",dict(all_passed=True))
            suite.save_json(replay/"toy"/"source.json",info)
            execute([exe(self.bins,"diagnose_a16_reuse"),bri,path,replay,suite.BUDGET],log)
            suite.write_table(replay/"summary.tsv",[dict(dataset="toy",**r)
                                                    for r in suite.read_table(replay/"reuse.tsv")])
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,elapsed_s=0.01,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=str(root),A16_SOURCE="",A16_DATASET="toy",
                                            A16_ROUNDS="1",A16_BRI="",SOURCE_RUN="")), \
                 patch.object(suite,"compile_tools",return_value=self.bins), \
                 patch.object(full,"measured",measure):
                self.assertEqual(suite.main(),0)
            run=next(p for p in root.glob("*-a16-direct-*") if p.is_dir())
            with tarfile.open(str(run)+".tar.gz") as arc:
                status=json.load(arc.extractfile(run.name+"/status.json"))
                self.assertTrue(status["all_passed"])
                self.assertEqual((status["builds"],status["query_checks"]),(6,12))
                self.assertFalse(any(x.endswith((".a13",".bri",".txt")) for x in arc.getnames()))
            current=fields(run/"toy"/"r1-cache32.log")
            pred=suite.read_json(run/"toy"/"source.json")["density"]
            self.assertIsNotNone(pred)
            with self.assertRaisesRegex(ValueError,"replay"):
                suite.validate_record(current,"cache32",fields(case/"m5.log"),dict(pred,hits="-1"))
            bad=command(self.app,bri,path,root/"bad.a13","adaptive",1)
            execute(bad,log,reject_message="metadata")
            self.assertFalse((root/"bad.a13").exists())
