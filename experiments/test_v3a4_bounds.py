"""A4 independent projection audit and paired operation counts. Synthetic only."""
from collections import Counter, defaultdict
from itertools import combinations, product
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from v3_core_bounds import BoundsQuery
from v3a4_bounds import SourceQuery, MODES


class History:
    def __init__(self, *args, **kwargs):
        self.trace = []
        self.events = {}
        self.exact_pairs = set()
        self.activations = Counter()
        super().__init__(*args, **kwargs)

    def _decide(self, i, j, phase):
        s = self.stats
        active = self.active
        reads, exact = s["prefix_reads"], s["fallback"]
        pending = s["predicate_qualify"]
        self.rule = None
        result = super()._decide(i, j, phase)
        self.trace.append((i, j, phase, result))
        if active != self.active:
            self.activations[i] += 1
            s["activations"] += 1
            s["active_visits"] += sum(self.mass[w] for w in self.witnesses[i])
        if s["fallback"] != exact:
            s["fallback_visits"] += sum(self.mass[w] for w in self.witnesses[j])
        if phase == "qualify":
            if s["fallback"] != exact:
                self.exact_pairs.add((i,j))
            s["q_reads"] += s["prefix_reads"]-reads
            s["q_exact"] += s["fallback"]-exact
            if s["predicate_qualify"] > pending:
                s["q_negative"] += not result
            self.events[i,j] = self.rule
        return result


class A2(History, BoundsQuery):
    pass


class A4(History, SourceQuery):
    def audit_progress(self, w, offset, hits, misses):
        prefix = self.postings[w][:offset]
        if hits + misses != offset or hits != sum(x in self.active_row for x in prefix) or len(prefix)!=offset:
            raise AssertionError("invalid prefix cursor")
        self.stats["cursor_checks"] += 1


def draws():
    rng = random.Random(20261216)
    for case in range(180):
        sizes = [rng.randrange(9,23),rng.randrange(6,18),rng.randrange(4,14)]
        relations = []
        for a,b in ((0,1),(1,2),(2,0)):
            pairs = [(x,y) for x in range(sizes[a]) for y in range(sizes[b])
                     if rng.random() < (0.12,0.24,0.45)[case%3]]
            relations.append((a,b,pairs+pairs[:2]))
        path = ("A-B-A","B-A-B","A-B-C-B-A","A-B-C-A-C-B-A")[case%4]
        for eps,mu in (("0.5",5),("0.9",5),("0.65",7),("1",2)):
            yield "mixed", (sizes,relations), eps,mu,path
    rng = random.Random(20261217)
    for k in (2,5,12):
        for shape in ("uniform","skew"):
            for _ in range(8):
                pairs = []
                for u in range(128):
                    first = rng.randrange(8 if shape=="skew" else 64)
                    rest = rng.sample([w for w in range(64) if w!=first],k-1)
                    pairs.extend((u,w) for w in [first,*rest])
                for eps in ("0.5","0.9"):
                    yield f"k{k}-{shape}", ([128,64],[(0,1,pairs)]), eps,5,"A-B-A"


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = Counter()

    @classmethod
    def tearDownClass(cls):
        print("audit", dict(cls.counts))

    def pairs(self, q, rows):
        ids = [m[0] for m in q.members]
        ranks = {u:i for i,u in enumerate(ids)}
        for i,u in enumerate(ids):
            nu = {ranks[x] for x in rows[u]}
            self.assertEqual(nu, q._neighbors(i))
            z = Counter(q.assignment[x] for x in nu)
            left = set(q.witnesses[i])
            for j in nu-{i}:
                v = ids[j]
                t = q._required(i,j)
                du,dv = len(nu),len(rows[v])
                if t > min(du,dv):
                    continue
                c = len(rows[u] & rows[v])
                shared = left.intersection(q.witnesses[j])
                p = q.evidence(i,j,shared)
                l0 = max(p.lower,p.s+p.x+p.y)
                g = miss = total = 0
                for w in q.witnesses[j]:
                    g += z[w]
                    miss += q.bucket[w]-z[w]
                    total += sum(x not in nu for x in q.postings[w])
                    self.assertTrue(g+p.x <= c <= dv-miss)
                    self.assertLessEqual(total-p.slack,dv-c)
                    self.counts["partial"] += 1
                self.assertTrue(p.lower <= l0 <= max(l0,g+p.x) <= c <=
                                min(du,g+q.residual[j]) <= p.upper)
                self.assertTrue(p.s+p.y <= g <= min(dv-q.residual[j],
                                p.s+q.residual[i],du-p.x))
                self.assertEqual(p.slack,sum(q.mass[w] for w in q.witnesses[j])
                                 -dv-len(q.witnesses[j])-len(shared)+2)
                self.assertTrue(p.slack >= 0 and dv-total <= c <= dv-total+p.slack)
                self.assertLessEqual(total,p.max_missing)
                if p.contained:
                    self.assertEqual(c,min(du,dv))
                if not q.gate(i,j,p,t):
                    self.assertTrue(g+p.x < t <= g+q.residual[j])
                    self.counts["gate_off"] += 1
                self.counts["pairs"] += 1

    def check(self, graph, eps, mu, path="A-B-A", alternate=False):
        index = RawBlockIndex(*graph)
        before = index.fingerprint()
        rows = full_path_rows(*graph,path)
        truth = reference(rows,eps,mu)
        base = A2(index,path,eps,mu,variant="merge")
        self.assertEqual(base.run(),truth)
        self.counts["inputs"] += 1
        result = {"A2":base}
        for i,j,_,answer in base.trace:
            u,v = base.members[i][0],base.members[j][0]
            self.assertEqual(answer,len(rows[u] & rows[v]) >= base._required(i,j))
        for mode in MODES:
            q = A4(index,path,eps,mu,mode=mode)
            self.assertEqual(q.run(),truth)
            self.assertEqual(q.trace,base.trace)
            result[mode] = q
            self.counts["variants"] += 1
            if q.n < mu:
                continue
            self.assertEqual((q.boundary,q.saved,q.spilled,q.exhausted,q.stats["rechecks"]),
                             (base.boundary,base.saved,base.spilled,base.exhausted,base.stats["rechecks"]))
            self.assertEqual(q.stats["pending"],base.stats["predicate_qualify"])
            self.assertEqual(q.stats["pending"],q.stats["predicate_qualify"]+q.stats["pre"])
            self.assertLessEqual(max(map(len,q.saved)),4)
            self.assertEqual(sum(q.activations.values()),q.stats["activations"])
            if mode=="DH":
                self.pairs(q,rows)
                self.counts["spilled"] += len(q.spilled)
                for k in ("rechecks","prefix_resumes","cursor_checks","prefix_stops"):
                    self.counts[k] += q.stats[k]
        if alternate and base.n >= mu:
            alt = A4(index,path,eps,mu,mode="DH",assignment="first")
            self.assertEqual(alt.run(),truth)
            self.assertEqual(alt.trace,base.trace)
            self.pairs(alt,rows)
            self.counts["alternate"] += 1
        self.assertEqual(index.fingerprint(),before)
        return result

    def test_exhaustive(self):
        cells = list(product(range(4),range(3)))
        for mask in range(4096):
            pairs = [p for i,p in enumerate(cells) if mask >> i & 1]
            self.check(([4,3],[(0,1,pairs)]),"0.5",3,alternate=True)
        edges = list(combinations(range(5),2))
        cells = list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1024):
            self.check(incidence(5,[p for i,p in enumerate(edges) if mask >> i & 1]),"0.9",5)
            a = [p for i,p in enumerate(cells[:6]) if mask >> i & 1]
            b = [p for i,p in enumerate(cells[6:],6) if mask >> i & 1]
            self.check(([3,2,2],[(0,1,a),(1,2,b)]),"0.7",2,"A-B-C-B-A")

    def test_special(self):
        for f in fixtures():
            self.check(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                       f["epsilon"],f["mu"],f.get("path","A-B-A"))
        for n,tables in [(0,[]),(6,[]),(3,[[0,1,2]]*3)]:
            self.check(posting_graph(n,tables),"1",3)
        self.check(incidence(8,[(0,j) for j in range(1,8)]),"0.5",3)
        for n,edges,eps in [(7,clique(range(7)),"1"),
                             (9,clique(range(1,8))+[(0,v) for v in (1,2,3,4,5,8)],"0.7")]:
            q = self.check(incidence(n,edges),eps,7)["DH"]
            self.assertTrue(q.spilled)
            self.assertGreater(q.stats["rechecks"],0)

    def test_examples(self):
        # Section 8. Force the local rule independently of earlier decisions.
        def setup(n,tables,eps):
            graph = posting_graph(n,tables)
            q = A4(RawBlockIndex(*graph),"A-B-A",eps,2)
            i,j = q.members.index([0]),q.members.index([1])
            p = q.evidence(i,j,set(q.witnesses[i]) & set(q.witnesses[j]))
            rows = full_path_rows(*graph,"A-B-A")
            return q,i,j,p,q._required(i,j),len(rows[0] & rows[1])

        for r in (0,7,8,9):
            tables = [[0,1],[1,*range(2,2+r),*range(20,38-r)],[0,*range(2,20)]]
            n = 38-r
            for x in range(2+r,20):
                tables.append([x,*range(n,n+19)])
                n += 19
            q,i,j,p,t,c = setup(n,tables,"0.5")
            self.assertEqual((p.lower,p.upper,t,c),(2,20,10,r+2))
            self.assertTrue(q.gate(i,j,p,t))
            self.assertEqual(q.probe(i,j,p,t),c>=t)
            g = sum(q.hist[w] for w in q.witnesses[j])
            self.assertEqual((g+p.x,g+q.residual[j]),(c,c))
            q.probe(j,i,q.evidence(j,i,p.shared),t)
            self.assertEqual(q.hist,Counter(q.assignment[x] for x in q._neighbors(j)))
            self.assertEqual(q.probe(i,j,p,t),c>=t)
            self.assertEqual(q.stats["builds"],3)

        common = [[0,1,2,3],[1,4,5,6],[1,7,8,9]]
        for n,tables,eps,expected,rule in [
                (16,common+[[0,*range(10,16)]],"0.6",(6,4,0),"d_no"),
                (12,common+[[0,4,5,7,8,10,11]],"0.8",(8,8,0),"d_yes"),
                (6,[[0,1],[1,2,3],[1,2,3],[0,4,5]],"0.5",(2,2,2),None),
                (8,[[0,1],[1,2,3,4],[1,2,3,5],[0,4],[0,5],[0,6,7]],
                 "0.6",(4,4,2),None)]:
            q,i,j,p,t,c = setup(n,tables,eps)
            self.assertEqual((t,c,p.slack),expected)
            q.rule = None
            self.assertEqual(q.scan(i,j,p,t),c>=t)
            self.assertEqual(q.rule,rule)
            if t==4:
                self.assertEqual(q.stats["fallback"],1)
                self.assertEqual(sum(rec[2] for rec in q.progress.values()),4)

    def test_resume(self):
        graph = posting_graph(13,[[0,1,2],[1,2,3,4,5,6],[2,7,8,9],[0,3,10,11,12]])
        q = A4(RawBlockIndex(*graph),"A-B-A","0.8",2)
        i,j,k = (q.members.index([u]) for u in range(3))
        for v,t in [(j,6),(k,7)]:
            self.assertEqual(q._required(i,v),t)
            self.assertFalse(q.scan(i,v,q.evidence(i,v,{0}),t))
            if v == j:
                self.assertLess(q.progress[1][0],6)
                self.assertEqual(q.progress[1][2],2)
        self.assertEqual(q.stats["prefix_resumes"],1)
        self.assertEqual(q.progress[1],(6,3,3))
        self.assertEqual(q.stats["shared_saved"],3)

    def test_paired(self):
        totals = defaultdict(Counter)
        for label,graph,eps,mu,path in draws():
            results = self.check(graph,eps,mu,path)
            self.collect(totals,label,eps,results)
            base = results["A2"]
            index = RawBlockIndex(*graph)
            control = A4(index,path,eps,mu,mode="A2")
            self.assertEqual(control.run(),base.result)
            self.assertEqual(control.trace,base.trace)
            self.assertEqual(control.exact_pairs,base.exact_pairs)
            self.assertEqual(control.stats["prefix_reads"],base.stats["prefix_reads"])
            chunked = {}
            for mode in ("A2",*MODES):
                q = A4(index,path,eps,mu,mode=mode,chunk=32)
                self.assertEqual(q.run(),base.result)
                self.assertEqual(q.trace,base.trace)
                if q.n >= mu:
                    self.assertEqual((q.boundary,q.saved,q.spilled,q.exhausted),
                                     (base.boundary,base.saved,base.spilled,base.exhausted))
                else:
                    self.assertFalse(q.trace)
                self.assertEqual(q.stats["pending"],base.stats["predicate_qualify"])
                self.counts["chunked"] += 1
                chunked[mode] = q
            self.collect(totals,"block-"+label,eps,chunked)
        fields = ("inputs raw_factors predicate_qualify q_negative pre endpoint contain "
                  "init_yes h_yes h_no d_yes d_no overlap shared_saved d_tables "
                  "gate_pass builds visits probes prefix_reads q_reads fallback q_exact "
                  "sources activations active_visits fallback_visits merge_copies "
                  "table_checks init_avoid yes_avoid no_avoid").split()
        print("group eps mode", *fields)
        for key,s in sorted(totals.items()):
            print(*key,*(s[k] for k in fields))

    def collect(self,totals,label,eps,results):
        self.assertEqual(results["S"].exact_pairs,results["E"].exact_pairs)
        self.assertTrue(results["D"].exact_pairs <= results["S"].exact_pairs)
        for mode,q in results.items():
            group = totals[label,eps,mode]
            group.update(q.stats)
            group["inputs"] += 1
            group["sources"] += len(q.activations)
        d,h = results["D"].events,results["H"].events
        for pair in results["S"].exact_pairs - results["D"].exact_pairs:
            rule = {"init_yes":"init_avoid","d_yes":"yes_avoid","d_no":"no_avoid"}[d[pair]]
            totals[label,eps,"D"][rule] += 1
        for pair,rule in d.items():
            if rule in ("d_yes","d_no","init_yes") and h[pair] in ("h_yes","h_no"):
                totals[label,eps,"DH"]["overlap"] += 1


if __name__ == "__main__":
    unittest.main()
