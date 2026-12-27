"""End-to-end A5-Slim controls and selector tests on synthetic HINs."""
import csv
import io
import json
import os
from pathlib import Path
import random
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from audit_semantics import (cluster_part, execute, full_path_rows, read_result,
                             read_roles, reference, write_hin)
import run_server_a5_slim as suite


def mapping(i):
    x=(i+20261225)&0xffffffff
    x=((x^(x>>16))*0x7feb352d)&0xffffffff
    x=((x^(x>>15))*0x846ca68b)&0xffffffff
    return (x^(x>>16))&1023


def tables(n,rows):
    return [n,len(rows)],[(0,1,[(u,w) for w,p in enumerate(rows) for u in p])]


def collision_case():
    # Eight centers share an 8-person posting and have 12 different private
    # neighbors each. The private members map to the same 12 bins in each row.
    groups={}
    for i in range(8,5000):
        groups.setdefault(mapping(i),[]).append(i)
    cols=[items[:8] for items in groups.values() if len(items)>=8][:12]
    assert len(cols)==12
    postings=[list(range(8))]+[[u]+[c[u] for c in cols] for u in range(8)]
    return tables(max(map(max,postings))+1,postings)


@unittest.skipUnless(os.getenv("A5_SLIM_BIN"),"requires compiled A5-Slim suite")
class SlimTests(unittest.TestCase):
    def setUp(self):
        self.bins=Path(os.environ["A5_SLIM_BIN"]).resolve()
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def check(self,graph,eps,path="A-B-A",prepared=True):
        case=Path(tempfile.mkdtemp(dir=self.root))
        bri=case/"base.bri"
        write_hin(case/"raw",*graph)
        builder="bri_build_core_index" if prepared else "bri_build_index"
        execute([suite.exe(self.bins,builder),case/"raw",bri],case/"build.log")
        truth=reference(full_path_rows(*graph,path),eps,5)
        records={}
        for label in suite.ARMS:
            out,log=case/label,case/(label+".log")
            execute(suite.command(self.bins,label,bri,path,eps,out),log)
            records[label]=suite.metrics(label,dict(suite.fields(log),status=0,max_rss_kb="1"))
            self.assertEqual(read_result(out/f"result-{eps}-5.txt",len(truth["cores"])),cluster_part(truth))
            roles=read_roles(out/f"roles-{eps}-5.txt",len(truth["cores"]))
            self.assertEqual(roles["roles"],truth["roles"])
            self.assertEqual(roles["memberships"],truth["memberships"])
        suite.check(records)
        return records,case

    def test_both_paths(self):
        rows,_=self.check(collision_case(),"0.9")
        self.assertEqual(rows["slim"]["pilot_owner_selected"],1)
        self.assertEqual(rows["slim"]["pilot_rejects"],8)
        self.assertEqual(rows["slim"]["disjoint_rejects"],28)
        self.assertGreater(rows["no_owner"]["exact_similarity_checks"],rows["slim"]["exact_similarity_checks"])
        for key in ("summary_bytes","activation_calls","pilot_work","endpoint_accepts",
                    "pilot_owner_selected","mask_tests","adaptive_full_checks"):
            bad={k:dict(row) for k,row in rows.items()}
            bad["slim"][key]+=10**8
            with self.assertRaises(ValueError,msg=key):
                suite.check(bad)
        rows,_=self.check(tables(8,[range(8)]),"1")
        self.assertFalse(rows["slim"]["pilot_queries"])
        self.assertFalse(rows["slim"]["pilot_owner_selected"])
        # Same posting sizes as the collision case, but the normal mask
        # rejects all center pairs. There is no marginal owner opportunity.
        distinct=[list(range(8))]+[[i,*range(8+12*i,20+12*i)] for i in range(8)]
        rows,_=self.check(tables(104,distinct),"0.9")
        self.assertEqual(rows["slim"]["pilot_queries"],8)
        self.assertEqual(rows["slim"]["pilot_incomplete"],0)
        self.assertEqual(rows["slim"]["pilot_owner_selected"],0)
        self.assertEqual(rows["slim"]["mask_rejects"],28)

    def test_incomplete_long_postings(self):
        # 8 centers, four disjoint 1200-leaf cliques. The large buckets
        # exceed the pilot budget. Ignoring unknown cases loses 16 rejects.
        postings=[list(range(8))]+[[*range((i//2)*4,(i//2+1)*4),
                  *range(8+1200*i,1208+1200*i)] for i in range(4)]
        case=self.root
        bri=case/"long.bri"
        write_hin(case/"raw",*tables(4808,postings))
        execute([suite.exe(self.bins,"bri_build_core_index"),case/"raw",bri],case/"build.log")
        rows={}
        for label in suite.ARMS:
            out,log=case/label,case/(label+".log")
            execute(suite.command(self.bins,label,bri,"A-B-A","0.9",out),log)
            rows[label]=suite.metrics(label,dict(suite.fields(log),status=0,max_rss_kb="1"))
            if label!="full":
                self.assertEqual(suite.hashes(out,"0.9"),suite.hashes(case/"full","0.9"))
        suite.check(rows)
        auto=rows["slim"]
        self.assertEqual((auto["core_vertices"],auto["clusters"]),(4800,4))
        self.assertGreater(auto["pilot_incomplete"],0)
        self.assertEqual(auto["pilot_owner_selected"],1)
        self.assertEqual(auto["disjoint_rejects"],16)
        self.assertEqual(rows["no_owner"]["qualify_predicates"],16)

    def test_endpoints_and_budget(self):
        p=[[0,1,2,3],[0,1,4],[0,5,6,7,8],[1,9,10,11,12],[1,9]]
        p.extend([x,*range(13,21)] for x in range(5,13))
        rows,_=self.check(tables(21,p),"0.5",prepared=False)
        self.assertEqual(rows["full"]["endpoint_accepts"],1)
        self.assertEqual(rows["slim"]["endpoint_accepts"],0)
        self.assertFalse(rows["slim"]["pilot_owner_selected"])
        rng=random.Random(1927)
        pairs=[(x,w) for x in range(240) for w in rng.sample(range(64),12)]
        graph=([240,64],[(0,1,pairs+pairs[:4])])
        rows,_=self.check(graph,"0.9")
        self.assertEqual(rows["slim"]["pilot_sources"],128)
        self.assertEqual(rows["slim"]["pilot_queries"],128)
        # Enough unknown pairs to keep the bounds conservatively.
        self.assertGreaterEqual(rows["slim"]["pilot_incomplete"],4)
        self.assertEqual(rows["slim"]["pilot_owner_selected"],1)
        self.check(([40,18,10],[(0,1,[(x,x%18) for x in range(40)]),
                   (1,2,[(x,w) for x in range(18) for w in rng.sample(range(10),3)])]),
                   "0.8","A-B-C-B-A")

    @unittest.skipUnless(os.getenv("A5_SLIM_LOCAL_CSV"),"optional 460-pair local experiment")
    def test_paired(self):
        from test_v3a5_capacity import paired
        columns=("summary_bytes","mask_tests","exact_similarity_checks","witness_entries_read",
                 "adaptive_full_checks","disjoint_accepts","disjoint_rejects","endpoint_accepts")
        results=[]
        for group,graph,eps,mu,path in paired():
            if mu!=5:
                continue
            rows,_=self.check(graph,eps,path,len(results)%2==0)
            r=dict(group=group,epsilon=eps,case=len(results))
            for name in suite.PILOT[:-1]:
                r[name]=rows["slim"][name]
            for arm in suite.ARMS:
                r.update({arm+"_"+k:rows[arm][k] for k in columns})
            results.append(r)
        self.assertEqual(len(results),460)
        with Path(os.environ["A5_SLIM_LOCAL_CSV"]).open("w",newline="",encoding="utf-8") as f:
            out=csv.DictWriter(f,fieldnames=list(results[0]))
            out.writeheader()
            out.writerows(results)

    def test_archive(self):
        _,case=self.check(tables(12,[range(5),range(5,10),[0,10],[5,10],[10,11]]),"0.4")
        source=dict(index=case,index_hashes={"base.bri":suite.digest(case/"base.bri")},
                    reference=suite.hashes(case/"full","0.4"))
        def measure(prefix,cmd,limit):
            log=prefix.with_suffix(".log")
            execute(cmd,log)
            return dict(suite.fields(log),status=0,max_rss_kb="1")
        with patch.object(suite.platform,"system",return_value="Linux"), \
             patch.dict(os.environ,dict(RESULT_ROOT=str(self.root))), \
             patch.dict(suite.CASES,dict(toy=("A-B-A","0.4")),clear=True), \
             patch.object(suite,"find_source",return_value=(case,dict(toy=source))), \
             patch.object(suite,"compile_suite",return_value=self.bins), \
             patch.object(suite,"measured",measure):
            self.assertEqual(suite.main(),0)
        with tarfile.open(next(self.root.glob("*.tar.gz"))) as arc:
            names={Path(n).name:n for n in arc.getnames()}
            self.assertEqual(json.load(arc.extractfile(names["status.json"]))["validated_runs"],16)
            with io.TextIOWrapper(arc.extractfile(names["runs.tsv"])) as stream:
                rows=list(csv.DictReader(stream,delimiter="\t"))
            for label in suite.ARMS:
                self.assertEqual(sorted(int(r["position"]) for r in rows if r["variant"]==label),
                                 [1,2,3,4])
            self.assertFalse(any(p.endswith((".txt",".bri")) for p in names))


if __name__=="__main__":
    unittest.main()
