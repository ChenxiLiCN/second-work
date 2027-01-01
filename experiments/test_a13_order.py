"""Check A13 schedules against an independent count of distinct right rows per block."""
from collections import Counter,defaultdict
import csv
import json
import os
from pathlib import Path
import random
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import run_server_a13_order as suite
import run_server_a13_full as full

from audit_semantics import full_path_rows,execute,write_hin,read_result,read_roles,reference,cluster_part
from run_server_ablation import fields
from run_server_v3a12 import exe
from test_factor_class_model import posting_graph
from v3a13_certificate import Certificate,half_rows

MODES=(("original",32),("grouped",32),("cost",32),("auto",32),
       ("original",64),("original",256),("auto",256),
       ("grouped",64),("grouped",256),("cost",256))


def oracle(rows):
    ids={}
    reps=[]
    members=[]
    for i,row in enumerate(rows):
        if row and row in ids:
            members[ids[row]].append(i)
        else:
            ids[row]=len(reps)
            reps.append(row)
            members.append([i])
    n=len(reps)
    weight=list(map(len,members))
    tables=defaultdict(set)
    volume=Counter()
    for i,row in enumerate(reps):
        for w in row:
            tables[w].add(i)
            volume[w]+=weight[i]
    parents=[min(r,key=lambda w:(-volume[w],w)) if r else float("inf") for r in reps]
    order=sorted(range(n),key=lambda i:(parents[i],i))
    pos={x:i for i,x in enumerate(order)}
    tile={}
    old=None
    block=-1
    count=0
    for i in sorted(order,key=weight.__getitem__):
        if old!=weight[i] or count==64:
            block+=1
            old=weight[i]
            count=0
        tile[i]=block
        count+=1
    lengths={w:len({tile[i] for i in ts}) for w,ts in tables.items()}
    cost=[sum(lengths[w] for w in r) for r in reps]
    incidence=[set().union(*(tables[w] for w in r)) for r in reps]
    demands={w:[set() for _ in range(4)] for w in (32,64,256)}
    pairs=common=0
    for i,row in enumerate(incidence):
        for j in row:
            if i>=j:
                continue
            pairs+=1
            common+=sum(weight[k] for k in row & incidence[j])
            if reps[i]<=reps[j] or reps[j]<=reps[i]:
                continue
            for k in range(4):
                a,b=(j,i) if k>=2 and cost[j]>cost[i] else (i,j)
                x,y=(pos[a],pos[b]) if k%2 else (a,b)
                for w in demands:
                    if x//w!=y//w:
                        demands[w][k].add((x//w,b))
    return pairs,common,{w:[(sum(cost[b] for _,b in r),len(r)) for r in ds]
                         for w,ds in demands.items()}


class RoundTests(unittest.TestCase):
    def test_balanced(self):
        for shift in range(6):
            runs=[suite.schedule(j,shift,True) for j in range(6)]
            for arm in suite.CONFIRM:
                self.assertEqual({r.index(arm)//2 for r in runs[:3]},{0,1,2})
                self.assertEqual({r.index(arm) for r in runs},set(range(6)))
            self.assertEqual(len({(x,y) for r in runs for x,y in zip(r,r[1:])}),30)


@unittest.skipUnless(os.getenv("A13_ORDER_BIN"),"build a13 first")
class Tests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A13_ORDER_BIN"]).resolve()
        self.a13=exe(self.bins,"a13")

    def check(self,graph,path="A-B-A",maximum=5,prepared=False,verify=False):
        rows=half_rows(graph,path)
        pairs,common,estimates=oracle(rows)
        out={}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write_hin(root/"raw",*graph)
            bri=root/"base.bri"
            log=root/"test.log"
            execute([exe(self.bins,"bri_build_core_index" if prepared else "bri_build_index"),
                     root/"raw",bri],log)
            for variant,width in MODES:
                costs=estimates[width]
                code=dict(original=0,grouped=1,cost=3,auto=costs.index(min(costs)))[variant]
                name=variant+str(width)
                target=root/(name+".a13")
                try:
                    execute([self.a13,"build",bri,path,maximum,"owner",target,0,variant,width],log)
                except RuntimeError:
                    self.fail(log.read_text())
                d=fields(log)
                self.assertEqual(int(d["selected_order"]),code)
                self.assertEqual((int(d["class_pairs"]),int(d["common_sum"])),(pairs,common))
                self.assertEqual((int(d["right_items"]),int(d["right_builds"])),costs[code])
                if variant=="auto":
                    for k in range(4):
                        self.assertEqual((int(d[f"predicted_items_{k}"]),int(d[f"predicted_builds_{k}"])),costs[k])
                binary=target.read_bytes()
                if name=="original32":
                    original=binary
                self.assertEqual(original,binary)
                self.assertEqual(int(d["block_width"]),width)
                out[name]=d
            for k in ("right_items","right_builds"):
                for order in ("original","grouped"):
                    self.assertLessEqual(int(out[order+"256"][k]),int(out[order+"64"][k]))
                    self.assertLessEqual(int(out[order+"64"][k]),int(out[order+"32"][k]))
            if verify:
                # Compare contents, not just final size. Include ambiguous ties.
                idx=Certificate.build(rows,maximum,width=32)[0].pack()
                projected=full_path_rows(*graph,path)
                wanted=set()
                for _,i,j in idx.edges:
                    u,v=idx.members[i][0],idx.members[j][0]
                    wanted.add((i,j,len(projected[u]&projected[v])))
                _,_,length,n,g,k,_=struct.unpack_from("<7Q",original)
                offset=56+length+4*(n+g)
                self.assertEqual(set(struct.iter_unpack("<III",original[offset:offset+12*k])),wanted)
                for mu in (2,maximum):
                    execute([self.a13,"query",target,path,"0.5",mu,root],log)
                    truth=reference(projected,"0.5",mu)
                    self.assertEqual(read_result(root/f"result-0.5-{mu}.txt",n),cluster_part(truth))
                    self.assertEqual(read_roles(root/f"roles-0.5-{mu}.txt",n)["roles"],truth["roles"])
        return out

    def test_blocks(self):
        self.check(posting_graph(7,[]),verify=True)
        self.check(posting_graph(142,[range(100),range(37,133),[1,3,103],range(37,133)]),
                   maximum=8,verify=True)
        rng=random.Random(140)
        for n in (31,32,33,64,65,129):
            pairs=[(x,w) for x in range(n) for w in rng.sample(range(39),rng.randint(1,8))]
            self.check(([n,39],[(0,1,pairs+pairs[:2])]),prepared=n%2==1,verify=True)
        graph=posting_graph(257,[[x for x in range(257) if x%8==i] for i in range(8)]+
                            [[i,(i+1)%257] for i in range(257)])
        d=self.check(graph,verify=True)
        self.assertLess(int(d["grouped32"]["right_items"]),int(d["original32"]["right_items"]))
        self.check(posting_graph(613,[range(0,613,3),range(0,613,5)]+
                                 [[i,(i+1)%613] for i in range(613)]),verify=True)

    def test_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            graph=posting_graph(80,[[i,(i+1)%80] for i in range(80)]+[range(5),range(40,80)])
            write_hin(root/"raw",*graph)
            bri=root/"base.bri"
            log=root/"build.log"
            execute([exe(self.bins,"bri_build_index"),root/"raw",bri],log)
            cert=root/"test.a13"
            execute([self.a13,"build",bri,"A-B-A",5,"owner",cert],log)
            previous=root/"prior-a13-full-run"
            (previous/"toy").mkdir(parents=True)
            suite.save_json(previous/"status.json",dict(all_passed=True))
            suite.save_json(previous/"toy"/"index.json",dict(path="A-B-A",bri_sha256=suite.digest(bri),
                            certificate_sha256=suite.digest(cert)))
            cfg=root/"cases.json"
            suite.save_json(cfg,dict(toy=dict(index=str(bri),path="A-B-A",epsilon="0.5")))
            def measure(prefix,cmd,limit):
                execute(cmd,prefix.with_suffix(".log"))
                return dict(fields(prefix.with_suffix(".log")),status=0,elapsed_s=0.01,max_rss_kb="1")
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A13_ORDER_ROUNDS="2",
                                            A13_CASES=str(cfg),A13_DATASET="")), \
                 patch.object(suite,"compile_order",return_value=self.bins), \
                 patch.object(full,"measured",measure):
                self.assertEqual(suite.main(),0)
            with tarfile.open(next(root.glob("*.tar.gz"))) as arc:
                name=next(root.glob("*-a13-order-*/status.json")).parent.name
                info=json.load(arc.extractfile(name+"/status.json"))
                self.assertEqual((info["builds"],info["variants"]),(10,5))
                self.assertFalse(any(n.endswith((".bri",".a13",".txt")) for n in arc.getnames()))
                self.assertEqual(json.load(arc.extractfile(name+"/toy/input.json"))["previous"],suite.digest(cert))
            with patch.object(suite.platform,"system",return_value="Linux"), \
                 patch.dict(os.environ,dict(RESULT_ROOT=tmp,A13_ORDER_ROUNDS="3",
                                            A13_CASES=str(cfg),A13_DATASET="")), \
                 patch.object(suite,"compile_order",return_value=self.bins), \
                 patch.object(full,"measured",measure):
                self.assertEqual(suite.main(True),0)
            with tarfile.open(next(root.glob("*-a13-confirm-*.tar.gz"))) as arc:
                name=next(root.glob("*-a13-confirm-*/status.json")).parent.name
                info=json.load(arc.extractfile(name+"/status.json"))
                self.assertTrue(info["all_passed"])
                self.assertEqual((info["builds"],info["variants"],info["paired_rows"]),(18,6,21))
                def table(filename):
                    data=arc.extractfile(name+"/"+filename).read().decode().splitlines()
                    return list(csv.DictReader(data,delimiter="\t"))
                builds=table("builds.tsv")
                self.assertEqual(len(builds),18)
                self.assertTrue(all(r["certificate_sha256"]==suite.digest(cert) for r in builds))
                self.assertEqual(len(table("summary.tsv")),6)
                self.assertEqual(len(table("paired.tsv")),21)
                self.assertFalse(any(n.endswith((".bri",".a13",".txt")) for n in arc.getnames()))
                typed=[{k:(int(v) if v.isdigit() else v) for k,v in t.items()} for t in builds]
                for r in typed:
                    for key in suite.TIMES+("child_cpu_ms","process_ms"):
                        r[key]=float(r[key])
                suite.validate(typed,3,True)
                for key in ("predicted_items_1","predicted_builds_3","position","common_sum"):
                    tampered=[dict(r) for r in typed]
                    next(r for r in tampered if r["variant"]=="auto256")[key]+=1
                    with self.assertRaises(ValueError):
                        suite.validate(tampered,3,True)

    @unittest.skipUnless(os.getenv("A13_ORDER_CSV"),"optional paired verification")
    def test_paired(self):
        from test_v3a5_capacity import paired
        total=defaultdict(Counter)
        count=0
        keys="classes class_pairs containment right_builds right_items probes local_pairs external_pairs common_sum stored_edges index_bytes".split()
        for group,graph,eps,mu,path in paired():
            if mu!=5 or eps!="0.5":
                continue
            count+=1
            for name,d in self.check(graph,path,prepared=count%2==0).items():
                s=total[group,name]
                s["inputs"]+=1
                s.update({k:int(d[k]) for k in keys})
                s["selected_"+d["selected_order"]]+=1
        self.assertEqual(count,230)
        with open(os.environ["A13_ORDER_CSV"],"w",encoding="utf8",newline="") as f:
            w=csv.writer(f)
            keys=["inputs",*keys,*(f"selected_{j}" for j in range(4))]
            w.writerow(["group","mode",*keys])
            for label,s in sorted(total.items()):
                w.writerow([*label,*(s[k] for k in keys)])


if __name__=="__main__":
    unittest.main()
