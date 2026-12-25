"""Small graph audit for A3. Only this test keeps histories and full projections."""
from collections import Counter, defaultdict
from itertools import combinations, product
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from v3_core_bounds import BoundsQuery
from v3a3_bounds import CrossQuery, MODES


class History:
    def __init__(self, *args, **kwargs):
        self.trace = []
        super().__init__(*args, **kwargs)

    def _decide(self, i, j, phase):
        before = self.stats["predicate_qualify"]
        result = super()._decide(i,j,phase)
        if self.stats["predicate_qualify"] > before and not result:
            self.stats["pending_false"] += 1
        self.trace.append((i,j,phase,result))
        return result


class A2(History, BoundsQuery):
    pass


class A3(History, CrossQuery):
    pass


def common_case(distinct):
    """Section 7.1: same or partially overlapping shared postings."""
    if distinct:
        tables = [[*range(18),18+2*j,19+2*j] for j in range(3)]
        size, widths = 24, [14,14,15,15]
    else:
        tables = [list(range(20)) for _ in range(3)]
        size, widths = 20, [15,15,16,16]
    for u in (0,1):
        for width in widths:
            targets = range(size,size+width)
            size += width
            tables.append([u,*targets])
            for x in targets:
                tables.append([x,*range(size,size+17)])
                size += 17
    return posting_graph(size,tables)


def heavy_case():
    tables = [[0,1]]
    size, shared = 2, []
    for u in (0,1):
        for _ in range(3):
            tables.append([u,*range(size,size+18)])
            size += 18
        shared.extend(range(size,size+21))
        tables.append([u,*range(size,size+21)])
        size += 21
        tables.extend([[u,*range(size,size+5)] for _ in range(64)])
        size += 5
    tables.extend([shared]*63)
    return posting_graph(size,tables)


def original_case(same):
    tables = [[0,1]]
    for u in (0,1):
        for w in range(4):
            start = 2 + (0 if same else 80*u) + 20*w
            tables.append([u,*range(start,start+20)])
    size = 162
    for x in range(2,162):
        tables.append([x,*range(size,size+21)])
        size += 21
    return posting_graph(size,tables)


class CrossTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = Counter()
        cls.rng = random.Random(18001)

    @classmethod
    def tearDownClass(cls):
        print("audit",dict(cls.audit))

    def pair_audit(self, q, rows):
        ids = [member[0] for member in q.members]
        for i, j in combinations(range(q.n),2):
            u,v = ids[i],ids[j]
            if v not in rows[u]:
                continue
            shared = set(q.witnesses[i]) & set(q.witnesses[j])
            union = {ids[x] for w in shared for x in q.postings[w]}
            exact = rows[u] & rows[v]
            other = exact - union
            heavy = sum(x in q.heavy for x in other)
            b = q.bounds_for(i,j,shared)
            self.assertTrue(len(union) <= b.common <= b.raw_common)
            self.assertTrue(len(other)-heavy <= b.light)
            self.assertTrue(heavy <= b.heavy <= b.lite_heavy <= b.raw_heavy)
            self.assertTrue(b.lower <= len(exact) <= b.full <= b.lite <= b.base <= b.a2)
            self.assertEqual(b, q.bounds_for(j,i,shared))
            threshold = q._required(i,j)
            if b.full == threshold and len(exact) == threshold:
                self.audit["equal_at_truth"] += 1
            if b.a2 >= threshold > b.full:
                self.audit["stronger_rejections"] += 1
                self.assertLess(b.lower + b.light,threshold)
            self.audit["pairs"] += 1
            self.audit["heavy_contributes"] += heavy > 0
            self.audit["common_tighter"] += b.common < b.raw_common
            self.audit["heavy_tighter"] += b.heavy < b.raw_heavy

    def check(self, graph, eps, mu, path="A-B-A", *, modes=("full",),
              partitions=("budget",), audit_pairs=True):
        index = RawBlockIndex(*graph)
        before = index.fingerprint()
        rows = full_path_rows(*graph,path)
        truth = reference(rows,eps,mu)
        base = A2(index,path,eps,mu,variant="merge")
        self.assertEqual(base.run(),truth)
        results = {"a2":base}
        self.audit["base_queries"] += 1
        for partition, mode in product(partitions,modes):
            q = A3(index,path,eps,mu,mode=mode,partition=partition)
            self.assertEqual(q.run(),truth,(path,eps,mu,mode,partition))
            self.assertEqual(q.trace,base.trace)
            self.audit["queries"] += 1
            results[mode] = q
            if q.n < mu:
                self.assertFalse(q.trace)
                self.audit["trivial"] += 1
                continue
            self.assertEqual((q.boundary,q.spilled,q.saved,q.exhausted),
                             (base.boundary,base.spilled,base.saved,base.exhausted))
            self.assertEqual(q.stats["rechecks"],base.stats["rechecks"])
            self.assertEqual(q.stats["predicate_total"]+q.stats["cross_rejects"],
                             base.stats["predicate_total"])
            self.assertEqual(q.stats["a2_pending"],base.stats["predicate_qualify"])
            self.assertEqual(q.stats["pending_false"]+q.stats["cross_rejects"],
                             base.stats["pending_false"])
            self.assertLessEqual(q.stats["cross_rejects"],q.stats["opportunities"])
            self.assertLessEqual(q.stats["cross_rejects"],q.stats["gate_pass"])
            self.assertLessEqual(q.stats["opportunities"],q.stats["a2_pending"])
            self.assertLessEqual(max(map(len,q.saved)),4)
            counts = Counter((min(i,j),max(i,j)) for i,j,_,_ in q.trace)
            self.assertLessEqual(max(counts.values(),default=0), 1 if mu<=5 else 2)
            if mu<=5:
                self.assertFalse(q.spilled)
                self.audit["no_replay"] += 1
            if partition=="budget":
                self.assertLessEqual(q.stats["co_updates"],q.stats["raw_factors"])
            self.audit["spills"] += bool(q.spilled)
            self.audit["replays"] += q.stats["rechecks"]
            if audit_pairs and mode=="full":
                self.pair_audit(q,rows)
        self.assertEqual(before,index.fingerprint())
        return results

    def test_hand_examples(self):
        for name,graph,expected in (
            ("separate",original_case(False),(2,82,18,18,18)),
            ("identical",original_case(True),(82,82,82,82,82)),
            ("common",common_case(False),(20,82,72,72,36)),
            ("overlap",common_case(True),(24,82,72,72,40)),
            ("heavy",heavy_case(),(2,44,44,29,28))):
            with self.subTest(name=name):
                rows = full_path_rows(*graph,"A-B-A")
                q = CrossQuery(RawBlockIndex(*graph),"A-B-A","0.5",5)
                i,j = q.members.index([0]),q.members.index([1])
                shared = set(q.witnesses[i]) & set(q.witnesses[j])
                b = q.bounds_for(i,j,shared)
                measured = (len(rows[0]&rows[1]),b.a2,b.base,b.lite,b.full)
                self.assertEqual(measured,expected)
                self.assertEqual(q._required(i,j),41)
                print(name,measured)
                truth = reference(rows,"0.5",5)
                baseline = A2(RawBlockIndex(*graph),"A-B-A","0.5",5,variant="merge")
                self.assertEqual(baseline.run(),truth)
                for mode in MODES:
                    query = A3(RawBlockIndex(*graph),"A-B-A","0.5",5,mode=mode)
                    self.assertEqual(query.run(),truth)
                    self.assertEqual(query.trace,baseline.trace)
                    if name == "heavy":
                        self.assertEqual(query.stats["cross_rejects"],int(mode in ("lite","heavy","full")))
                    if name == "common":
                        self.assertEqual(query.stats["cross_rejects"],124+int(mode in ("common","full")))
                    if mode in ("base","lite","full"):
                        print("scheduled",name,mode,query.stats["a2_pending"],
                              query.stats["cross_rejects"],query.stats["prefix_reads"])
                    self.audit["case_queries"] += 1

    def test_exhaustive_binary_incidence(self):
        cells = list(product(range(4),range(3)))
        for mask in range(1<<len(cells)):
            pairs = [pair for i,pair in enumerate(cells) if mask & (1<<i)]
            graph = ([4,3],[(0,1,pairs)])
            mixed = frozenset(x for x in range(4) if self.rng.getrandbits(1))
            self.check(graph,"0.5",3,partitions=("budget","all_light","all_heavy",mixed))

    def test_simple_graphs_and_long_paths(self):
        edges = list(combinations(range(5),2))
        cells = list(product(range(3),range(2)))+list(product(range(2),range(2)))
        for mask in range(1<<10):
            graph = incidence(5,[p for i,p in enumerate(edges) if mask & (1<<i)])
            self.check(graph,"0.9",5)
            first = [x for i,x in enumerate(cells[:6]) if mask & (1<<i)]
            second = [x for i,x in enumerate(cells[6:],6) if mask & (1<<i)]
            self.check(([3,2,2],[(0,1,first),(1,2,second)]),"0.7",2,"A-B-C-B-A")

    def test_special_inputs(self):
        for f in fixtures():
            graph = incidence(f["n"],f["edges"],f.get("duplicate",False))
            self.check(graph,f["epsilon"],f["mu"],f.get("path","A-B-A"),modes=MODES)
        self.check(posting_graph(0,[]),"1",2)
        self.check(posting_graph(6,[]),"1",5)
        self.check(posting_graph(3,[[0,1,2]]*3),"1",3,modes=MODES,
                   partitions=("budget","all_light","all_heavy",frozenset({0,2})))
        self.check(incidence(8,[(0,j) for j in range(1,8)]),"0.5",3,modes=MODES)
        self.check(incidence(7,clique(range(7))),"1",7,modes=MODES)
        edges = clique(range(1,8))+[(0,v) for v in (1,2,3,4,5,8)]
        self.check(incidence(9,edges),"0.7",7,modes=MODES)

    def test_paired_ablations(self):
        rng = random.Random(20261216)
        totals = defaultdict(Counter)
        for case in range(180):
            sizes = [rng.randrange(9,23),rng.randrange(6,18),rng.randrange(4,14)]
            relations = []
            for a,b in ((0,1),(1,2),(2,0)):
                pairs = [(x,y) for x in range(sizes[a]) for y in range(sizes[b])
                         if rng.random() < (0.12,0.24,0.45)[case%3]]
                relations.append((a,b,pairs+pairs[:2]))
            path = ("A-B-A","B-A-B","A-B-C-B-A","A-B-C-A-C-B-A")[case%4]
            for eps,mu in (("0.5",5),("0.9",5),("0.65",7),("1",2)):
                results = self.check((sizes,relations),eps,mu,path,modes=MODES)
                for mode,q in results.items():
                    for key in ("predicate_total","predicate_qualify","cross_rejects",
                                "opportunities","prefix_reads","fallback","raw_factors",
                                "co_updates","heavy_entries","merge_entries","link_reads",
                                "base_rejects","common_only","heavy_only","either","joint_only",
                                "gate_pass","pending_false"):
                        totals[eps,mode][key] += q.stats[key]
                    totals[eps,mode]["inputs"] += 1
                rejects = {v:results[v].stats["cross_rejects"] for v in MODES}
                self.assertTrue(rejects["base"] <= rejects["lite"] <= rejects["full"])
                for mode in ("common","heavy"):
                    self.assertTrue(rejects["base"] <= rejects[mode] <= rejects["full"])
        for label,counts in sorted(totals.items()):
            self.assertEqual(counts["inputs"],180)
            print("paired",label,dict(counts))

    def diagnose_slack(self, query):
        """Hindsight only: replace one scalar estimate at a time on the same misses."""
        self.assertFalse(query.heavy)
        tables = list(map(set,query.postings))
        counts = Counter()
        for i,j,phase,answer in query.trace:
            if phase != "qualify" or answer:
                continue
            left, right = set(query.witnesses[i]), set(query.witnesses[j])
            shared = left & right
            bounds = query.bounds_for(i,j,shared)
            t = query._required(i,j)
            if bounds.a2 < t:
                continue
            counts["false"] += 1
            common = set().union(*(tables[w] for w in shared))
            cross = 0
            for a,b in product(left-shared,right-shared):
                cross += len(tables[a] & tables[b])
                counts["probes"] += 1
            self.assertLessEqual(min(cross,query.n), bounds.light)
            self.assertLessEqual(len(common), bounds.common)
            counts["actual"] += bounds.full < t
            counts["exact_common"] += len(common)+bounds.light < t
            counts["exact_cross"] += bounds.common+cross < t
            counts["both"] += len(common)+cross < t
        self.assertEqual(counts["actual"],query.stats["cross_rejects"])
        return counts

    def test_density_sweep(self):
        rng = random.Random(20261217)
        for degree in (2,5,12):
            for shape in ("uniform","skew"):
                totals = defaultdict(Counter)
                for _ in range(8):
                    # Same witness domain. In skewed cases the first draw is
                    # concentrated in the first eight witnesses.
                    pairs = []
                    for u in range(128):
                        first = rng.randrange(8 if shape=="skew" else 64)
                        rest = rng.sample([w for w in range(64) if w!=first],degree-1)
                        pairs.extend((u,w) for w in [first,*rest])
                    graph = ([128,64],[(0,1,pairs)])
                    for eps in ("0.5","0.9"):
                        result = self.check(graph,eps,5,modes=("base","lite","full"))
                        for mode,query in result.items():
                            totals[eps,mode].update(query.stats)
                        # Counterfactual: charge every ordered co-occurrence.
                        # Same input and schedule, independent of the default budget.
                        expanded = A3(RawBlockIndex(*graph),"A-B-A",eps,5,partition="all_light")
                        self.assertEqual(expanded.run(),result["a2"].result)
                        self.assertEqual(expanded.trace,result["a2"].trace)
                        self.assertEqual(expanded.stats["co_updates"],128*degree*(degree-1))
                        totals[eps,"expanded"].update(expanded.stats)
                        slack = self.diagnose_slack(expanded)
                        self.assertEqual(slack["false"],result["a2"].stats["pending_false"])
                        totals[eps,"slack"].update(slack)
                        self.audit["expanded_queries"] += 1
                for eps in ("0.5","0.9"):
                    a2,base,lite,full = [totals[eps,m] for m in ("a2","base","lite","full")]
                    expanded = totals[eps,"expanded"]
                    print("diagnostic",degree,shape,eps,dict(totals[eps,"slack"]))
                    print("all_light",degree,shape,eps,"rejects",expanded["cross_rejects"],
                          "co_updates",expanded["co_updates"],"prefix_reads",expanded["prefix_reads"])
                    print("density columns: k shape eps pending false gate_pass base lite full "
                          "reads_a2 reads_full updates H_entries F common_only heavy_only either joint")
                    print("density",degree,shape,eps,a2["predicate_qualify"],a2["pending_false"],
                          full["gate_pass"],base["cross_rejects"],lite["cross_rejects"],
                          full["cross_rejects"],a2["prefix_reads"],full["prefix_reads"],
                          full["co_updates"],full["heavy_entries"],full["raw_factors"],
                          full["common_only"],full["heavy_only"],full["either"],full["joint_only"])


if __name__ == "__main__":
    unittest.main()
