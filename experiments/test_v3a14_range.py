"""Proof checks for A14. No Linux runner or production changes required."""
from collections import Counter,defaultdict
import csv
from fractions import Fraction
from itertools import combinations
import os
from pathlib import Path
import random
import struct
import tempfile
import unittest

from audit_semantics import full_path_rows,reference,incidence,clique,fixtures,write_hin,execute
from test_factor_class_model import posting_graph
from test_v3a5_capacity import paired
from v3a13_certificate import Certificate,Sparse,half_rows
from v3a13_prune import selective
from v3a14_range import query,shrink


def read_local(path):
    # Only for temporary files made by the local executable during this test.
    buf=path.read_bytes()
    magic,m,length,n,g,k,r=struct.unpack_from("<7Q",buf)
    assert magic==0x3130303331414e48 and len(buf)==64+length+4*(n+g+r)+12*k
    pos=56+length
    members=[[] for _ in range(g)]
    for i,(v,) in enumerate(struct.iter_unpack("<I",buf[pos:pos+4*n])):
        members[v].append(i)
    pos+=4*n
    degree=list(struct.unpack_from(f"<{g}I",buf,pos))
    pos+=4*g
    edges=[]
    for i,j,c in struct.iter_unpack("<III",buf[pos:pos+12*k]):
        edges.append((Fraction(c*c,degree[i]*degree[j]),i,j))
    pos+=12*k
    raw=struct.unpack_from(f"<{r}I",buf,pos)
    tables=[]
    i=0
    while i<r:
        end=i+1+raw[i]
        tables.append(raw[i+1:end])
        i=end
    assert i==r
    return Sparse(m,members,tables,edges),degree


def prepare(graph,path,m):
    rows=full_path_rows(*graph,path)
    index,counts=Certificate.build(half_rows(graph,path),m,width=32)
    cert=index.pack()
    degree=[len(rows[x[0]]) for x in cert.members]
    cert.postings=[p for p in cert.postings if len(p)>1]
    return rows,cert,degree,counts


class Tests(unittest.TestCase):
    def test_shrink(self):
        # Equal scores, heavy classes, isolates and repeated capacity changes.
        for graph in (incidence(12,clique(range(12))),posting_graph(11,[]),
                      ([9,4],[(0,1,[(i,w) for i in range(9) for w in (i%4,(i+1)%4)])])):
            _,source,_,_=prepare(graph,"A-B-A",8)
            with self.assertRaises(ValueError):
                shrink(source,9)
            with self.assertRaises(ValueError):
                shrink(source,1)
            reduced=source
            for m in range(8,1,-1):
                _,fresh,_,_=prepare(graph,"A-B-A",m)
                reduced=shrink(reduced,m)
                self.assertCountEqual(reduced.edges,fresh.edges)
                self.assertCountEqual(shrink(source,m).edges,fresh.edges)

    def check(self,graph,path,m,epsilons,mus):
        rows,cert,degree,counts=prepare(graph,path,m)
        for eps in epsilons:
            for mu in mus:
                self.assertEqual(query(cert,degree,eps,mu),reference(rows,eps,mu),(m,eps,mu))

    def test_exact_boundary(self):
        for m in range(2,10):
            n=m+2
            graph=incidence(n,clique(range(n)))
            rows,cert,degree,c=prepare(graph,"A-B-A",m)
            want=reference(rows,"1",m+2)
            self.assertEqual(c["pairs"]-len(cert.edges),1)
            wrong=Sparse(m+2,cert.members,cert.postings,cert.edges).query("1",m+2)
            self.assertEqual(wrong["cores"].count(False),2)
            self.assertEqual(query(cert,degree,"1",m+1),reference(rows,"1",m+1))
            s=Counter()
            self.assertEqual(query(cert,degree,"1",m+2,stats=s),want)
            self.assertEqual(s["output_pairs"],0)
            self.assertEqual(s["vote_pairs"],2)
        # An early-cut certificate is not licensed for the extra threshold.
        graph=incidence(6,clique(range(6)))
        reduced,_=selective(half_rows(graph,"A-B-A"),5,refresh=1)
        low=Sparse(6,reduced.members,reduced.postings,reduced.edges)
        self.assertNotEqual(low.query("1",6),reference(full_path_rows(*graph,"A-B-A"),"1",6))

    def test_exhaustive(self):
        pairs=list(combinations(range(5),2))
        for mask in range(1024):
            graph=incidence(5,[p for i,p in enumerate(pairs) if mask>>i&1])
            self.check(graph,"A-B-A",2,["0.4","0.5","2/3","0.9","1"],[3,4,5])
        for mask in range(4096):
            graph=([4,3],[(0,1,[divmod(k,3) for k in range(12) if mask>>k&1])])
            self.check(graph,"A-B-A",2,["0.5","1"],[3,4])

    def test_weighted(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f.get("path","A-B-A"),2,[f["epsilon"]],[f["mu"],3,4,5,8])
        self.check(posting_graph(0,[]),"A-B-A",2,["0.5"],[3,4,5])
        self.check(posting_graph(8,[]),"A-B-A",2,["0.5"],[3,4,5])
        rng=random.Random(1414)
        for i in range(80):
            n=rng.randint(10,28)
            edges=[(x,w) for x in range(n) for w in rng.sample(range(12),rng.randint(1,5))]
            graph=([n,12],[(0,1,edges+edges[:2])])
            m=rng.randrange(2,7)
            self.check(graph,"A-B-A",m,["0.35","0.7","0.95"],[m+1,m+2,m+3,m+5,n+1])

    def test_paired(self):
        agg=defaultdict(Counter)
        count=0
        for group,graph,eps,mu,path in paired():
            if mu!=5 or eps!="0.5":
                continue
            count+=1
            rows,c5,d,c=prepare(graph,path,5)
            _,c4,dd,_=prepare(graph,path,4)
            self.assertEqual(d,dd)
            self.assertTrue(set(c4.edges)<=set(c5.edges))
            self.assertCountEqual(shrink(c5,4).edges,c4.edges)
            for epsilon in ("0.5","0.9"):
                for threshold in (5,6,7,8,10):
                    cert=c4 if threshold==5 else c5
                    s=agg[group,epsilon,threshold]
                    local=Counter()
                    want=reference(rows,epsilon,threshold)
                    self.assertEqual(query(cert,d,epsilon,threshold,stats=local),want,
                                     (count,group,epsilon,threshold))
                    if threshold==7:
                        self.assertEqual(local["output_pairs"],0)
                    s.update(local)
                    s.update(inputs=1,classes=len(d),edges4=len(c4.edges),edges5=len(c5.edges),
                             class_pairs=c["pairs"],omitted=c["pairs"]-len(cert.edges))
        self.assertEqual(count,230)
        if os.getenv("A14_RANGE_CSV"):
            keys="inputs classes edges4 edges5 class_pairs omitted direct risk weak maybe expanded inverse_items posting_reads vote_pairs positive_votes output_pairs positive_output no_expansion".split()
            with open(os.environ["A14_RANGE_CSV"],"w",encoding="utf8",newline="") as f:
                out=csv.writer(f)
                out.writerow(["group","epsilon","mu",*keys])
                for k,s in sorted(agg.items()):
                    out.writerow([*k,*(s[x] for x in keys)])

    @unittest.skipUnless(os.getenv("A14_BIN_DIR"),"optional C++ v1 file check")
    def test_persisted(self):
        exe=Path(os.environ["A14_BIN_DIR"]).resolve()/("a13.exe" if os.name=="nt" else "a13")
        builder=exe.with_name("bri_build_index"+exe.suffix)
        cases=queries=0
        sizes=defaultdict(Counter)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for group,graph,eps,mu,path in paired():
                if mu!=5 or eps!="0.5":
                    continue
                cases+=1
                folder=root/str(cases)
                folder.mkdir()
                write_hin(folder/"raw",*graph)
                bri=folder/"base.bri"
                log=folder/"run.log"
                rows=full_path_rows(*graph,path)
                execute([builder,folder/"raw",bri],log)
                previous=set()
                for m in (4,5):
                    target=folder/f"m{m}.a13"
                    execute([exe,"build",bri,path,m,"owner",target],log)
                    cert,d=read_local(target)
                    stored=set(cert.edges)
                    self.assertTrue(previous<=stored)
                    if m==5:
                        self.assertEqual(cert.members,small.members)
                        self.assertEqual(cert.postings,small.postings)
                        self.assertEqual(d,small_degree)
                        self.assertCountEqual(shrink(cert,4).edges,small.edges)
                    else:
                        small,small_degree=cert,d
                    previous=stored
                    sizes["large" if group.startswith("large") else "main",m].update(
                        files=1,edges=len(stored),bytes=target.stat().st_size)
                    self.assertEqual(d,[len(rows[x[0]]) for x in cert.members])
                    for threshold in (m+1,m+2,m+3):
                        for eps in ("0.5","0.9"):
                            self.assertEqual(query(cert,d,eps,threshold),reference(rows,eps,threshold))
                            queries+=1
        print("serialized inputs",cases,"queries",queries)
        for key,total in sorted(sizes.items()):
            print(*key,dict(total))
        self.assertEqual((cases,queries),(230,2760))


if __name__=="__main__":
    unittest.main()
