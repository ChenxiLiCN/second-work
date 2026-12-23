"""Exhaustive tiny HIN checks against the independent full-path oracle."""
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations, product
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from test_factor_class_model import posting_graph
from v3_core_bounds import BoundsQuery, VARIANTS


class AuditedQuery(BoundsQuery):
    """Only the auditor holds a pair history. The query sees no oracle data."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.history = defaultdict(list)

    def _decide(self, i, j, phase):
        decision = super()._decide(i, j, phase)
        self.history[min(i,j), max(i,j)].append((phase, i, decision))
        return decision


def mixed_table(m):
    # Disjoint private groups and one shared posting over the centers.
    rows = [range(m)]
    for center in range(m):
        for _ in range(5):
            start = m*len(rows)
            rows.append([center, *range(start, start+m)])
    return posting_graph(m*len(rows), rows)


class V3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = Counter()

    @classmethod
    def tearDownClass(cls):
        print("audit", dict(cls.audit))

    def compare(self, graph, eps, mu, path="A-B-A", variants=None):
        counts, relations = graph
        index = RawBlockIndex(counts, relations)
        before = index.fingerprint()
        rows = full_path_rows(counts, relations, path)
        expected = reference(rows, eps, mu)
        result = {}
        for variant in variants or VARIANTS:
            query = AuditedQuery(index,path,eps,mu,variant=variant)
            self.assertEqual(query.run(), expected, (graph, path, eps, mu, variant))
            self.assertEqual(index.fingerprint(), before)
            self.audit["queries"] += 1
            if mu <= len(rows):
                self.audit_query(query, rows, expected, Fraction(eps))
            result[variant] = query
        return result

    def audit_query(self, q, rows, expected, eps):
        ids = [group[0] for group in q.members]
        self.assertEqual(ids, sorted(range(q.n), key=lambda u: (len(rows[u]),u)))
        self.assertEqual(q.degree,[len(rows[u]) for u in ids])
        observed = set()
        owned_spill = 0
        positives = defaultdict(set)
        for i, u in enumerate(ids):
            # Re-enumerate a complete row even when qualification stopped early.
            stream = list(q.merged(i))
            retained = {j:(lo,hi) for j,lo,hi in stream}
            self.assertEqual([j for j,_,_ in stream],sorted(retained))
            if q.omitted[i]:
                self.assertLess((2*q.residual[i]+q.tail[i])*(eps.numerator**2+eps.denominator**2),
                                2*eps.numerator**2*len(rows[u]))
            true_count = 1
            for j, v in enumerate(ids):
                if i == j or v not in rows[u]:
                    self.assertNotIn(j, retained)
                    continue
                a,b = len(rows[u]),len(rows[v])
                intersection = len(rows[u] & rows[v])
                truth = intersection**2 * eps.denominator**2 >= a*b*eps.numerator**2
                true_count += int(truth)
                if min(a,b)*eps.denominator**2 < max(a,b)*eps.numerator**2:
                    self.assertNotIn(j, retained)
                    continue
                shared = set(q.witnesses[i]).intersection(q.witnesses[j])
                visible = shared - (q.omitted[i] & q.omitted[j])
                self.assertEqual(j in retained, bool(visible))
                if not visible:
                    self.assertFalse(truth, ("similar edge lost", u,v))
                    self.audit["dropped_unordered"] += int(i<j)
                    continue
                lo,hi = retained[j]
                self.assertLessEqual(lo,intersection)
                self.assertLessEqual(intersection,hi)
                self.audit["checked_bounds"] += 1
                if visible != shared:
                    self.audit["partial_deliveries"] += 1
                if i >= j:
                    continue
                observed.add((i,j))
                calls = q.history.get((i,j),[])
                self.assertTrue(all(answer == truth for _,_,answer in calls))
                owners = [src for phase,src,_ in calls if phase=="qualify"]
                self.assertLessEqual(len(owners),1)
                self.assertLessEqual(len(calls)-len(owners),1)
                owner = owners[0] if owners else None
                self.assertEqual(q.owner(i,j),owner)
                if truth and owner is not None:
                    positives[owner].add(j if owner==i else i)
                if owner in q.spilled:
                    owned_spill += 1
                else:
                    self.assertLessEqual(len(calls),1)
            self.assertGreaterEqual(q.core_upper(i),true_count)
            if i in q.extra_core:
                self.assertTrue(expected["cores"][u])
            if i in q.extra_noncore:
                self.assertFalse(expected["cores"][u])
        self.assertTrue(q.history.keys() <= observed)
        for i, saved in enumerate(q.saved):
            self.assertLessEqual(len(positives[i]), q.mu-1)
            self.assertEqual(i in q.spilled,len(positives[i])>q.capacity)
            self.assertCountEqual(saved, [] if i in q.spilled else positives[i])
        total = sum(map(len,q.history.values()))
        self.assertEqual(total, sum(q.stats[k] for k in ("qualify","connect","border")))
        self.assertEqual(q.stats["rechecks"],total-len(q.history))
        self.audit["rechecks"] += q.stats["rechecks"]
        self.audit["overflow_queries"] += bool(q.spilled)
        self.assertLessEqual(total,len(observed)+owned_spill)
        if q.mu <= 5:
            self.assertFalse(q.spilled)
            self.assertEqual(q.stats["rechecks"],0)
            self.audit["no_replay_checks"] += 1

    def test_one_sided_zero_mass(self):
        # One side can omit z, but the other endpoint must still be visible.
        graph = posting_graph(7,[[0,2,3,4,5,6],[1,2],[0,1]])
        q = self.compare(graph,"0.6",2)["full"]
        self.assertEqual(q.bucket[2],0)
        self.assertEqual(q.result["memberships"][1], [0])
        self.assertTrue(q.result["cores"][0] and q.result["cores"][1])

    def test_both_sides_must_keep_equality(self):
        q = self.compare(posting_graph(2,[[0,1]]),"1",2)["full"]
        self.assertEqual(q.omitted,[set(),set()])
        self.assertEqual(q.result["cores"],[True,True])

    def test_missing_mass_added_to_upper(self):
        q = self.compare(posting_graph(6,[[0,1,x] for x in range(2,6)]),"1",2)["full"]
        i,j = q.members.index([0]), q.members.index([1])
        self.assertGreater(min(q.tail[i],q.tail[j]),0)
        self.assertEqual(next(hi for v,lo,hi in q.merged(i) if v==j),6)
        self.assertTrue(q.result["cores"][0])

    def test_multi_support_and_duplicate_support(self):
        q = self.compare(posting_graph(5,[[0,1,2],[0,3,4]]),"0.7",5)["full"]
        self.assertIn(q.members.index([0]),q.extra_core)
        graph = posting_graph(7,[[0,1,2],[0,1,2],[0,3],[0,4],[3,5,6],[4,5,6]])
        q = self.compare(graph,"0.7",5)["full"]
        self.assertNotIn(q.members.index([0]),q.extra_core)

    def test_mixed_table_and_roles(self):
        for m in (5,8,12):
            queries = self.compare(mixed_table(m),"0.5",5)
            self.assertEqual(queries["v2"].stats["qualify"],m*(m-1)//2)
            self.assertEqual(queries["full"].stats["qualify"],0)
            self.assertEqual(queries["full"].result["roles"][:m],["hub"]*m)
            self.assertEqual(len(queries["full"].extra_noncore),m)

    def test_roles_spills_and_special_inputs(self):
        for f in fixtures():
            self.compare(incidence(f["n"],f["edges"],f.get("duplicate",False)),
                         f["epsilon"],f["mu"],f.get("path","A-B-A"))
        self.compare(posting_graph(0,[]),"1",2)
        self.compare(incidence(8,[(0,v) for v in range(1,8)]),"0.5",3)
        edges = clique(range(1,8))+[(0,v) for v in (1,2,3,4,5,8)]
        cases = self.compare(incidence(9,edges),"0.7",7)
        q = cases["full"]
        i = q.members.index([0])
        self.assertEqual(q.core_upper(i),6)
        self.assertIn(i,q.extra_noncore)
        self.assertIn(i,cases["v2"].spilled)
        self.assertNotIn(i,q.spilled)
        self.assertEqual(q.result["memberships"][0],[1])
        # Raise vertex 8's degree to 8. It is compatible but dissimilar,
        # and ordered after the five positive neighbors of vertex 0.
        graphs = [incidence(7,clique(range(7))),
                  incidence(16,edges+[(8,v) for v in range(9,16)])]
        for graph,eps,phase in zip(graphs,("1","0.7"),("connect","border")):
            q = self.compare(graph,eps,7)["full"]
            if phase == "border":
                self.assertEqual(q.core_upper(q.members.index([0])),7)
                self.assertIn(q.members.index([0]),q.spilled)
                self.assertEqual(q.result["memberships"][0],[1])
            self.assertTrue(any(len(seq)==2 and seq[-1][0]==phase for seq in q.history.values()))

    def test_all_four_by_three(self):
        cells = list(product(range(4),range(3)))
        for mask in range(1<<len(cells)):
            pairs = [pair for i,pair in enumerate(cells) if mask & (1<<i)]
            for eps,mu in product(("0.5","0.8","1"),(2,3,4)):
                self.compare(([4,3], [(0,1,pairs)]),eps,mu,variants=("full",))

    def test_all_five_vertices(self):
        edges = list(combinations(range(5),2))
        for mask in range(1<<len(edges)):
            graph = incidence(5,[pair for i,pair in enumerate(edges) if mask & (1<<i)])
            for eps,mu in product(("0.4","0.6","0.8","1"),(2,3,4,5)):
                self.compare(graph,eps,mu,variants=("full",))

    def test_all_long_paths(self):
        cells = list(product(range(3),range(2))) + list(product(range(2),range(2)))
        for mask in range(1<<len(cells)):
            edges = [x for i,x in enumerate(cells[:6]) if mask & (1<<i)]
            middle = [x for i,x in enumerate(cells[6:],6) if mask & (1<<i)]
            for eps,mu in product(("0.7","1"),(2,3)):
                self.compare(([3,2,2],[(0,1,edges),(1,2,middle)]),eps,mu,"A-B-C-B-A",("full",))

    def test_same_input_ablations(self):
        rng = random.Random(20261216)
        totals = {v:Counter() for v in VARIANTS}
        paired = Counter()
        by_param = defaultdict(Counter)
        for case in range(180):
            sizes = [rng.randrange(9,23),rng.randrange(6,18),rng.randrange(4,14)]
            relations = []
            for a,b in ((0,1),(1,2),(2,0)):
                pairs = [(x,y) for x in range(sizes[a]) for y in range(sizes[b])
                         if rng.random() < (0.12,0.24,0.45)[case%3]]
                relations.append((a,b,pairs+pairs[:2]))
            path = ("A-B-A","B-A-B","A-B-C-B-A","A-B-C-A-C-B-A")[case%4]
            for eps,mu in (("0.5",5),("0.9",5),("0.65",7),("1",2)):
                queries = self.compare((sizes,relations),eps,mu,path)
                for variant,q in queries.items():
                    paired[variant] += 1
                    totals[variant].update({k:v for k,v in q.stats.items() if k != "peak_saved"})
                    if mu == 5:
                        for key in ("predicate_total","prefix_reads","fallback","direct_yes","direct_no"):
                            by_param[eps,variant][key] += q.stats[key]
                for variant in ("posting","merge"):
                    self.assertEqual(queries[variant].history, queries["v2"].history)
                    self.assertEqual(queries[variant].stats["predicate_total"] +
                                     queries[variant].stats["direct_yes"] +
                                     queries[variant].stats["direct_no"],
                                     queries["v2"].stats["predicate_total"])
        for key in ("direct_yes","direct_no","extra_core","extra_noncore","overflow_rows",
                    "prefix_reads","rechecks","cut_skipped","omitted_incidences"):
            self.assertGreater(totals["full"][key],0,key)
        for variant,counts in totals.items():
            print("paired",variant,paired[variant],dict(counts))
        for (eps,variant),counts in sorted(by_param.items()):
            print("mu=5",eps,variant,dict(counts))


if __name__ == "__main__":
    unittest.main()
