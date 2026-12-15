"""Phase 1. Synthetic correctness and work-bound checks, no real datasets."""
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations, product
import random
import unittest

from audit_semantics import clique, fixtures, full_path_rows, incidence, reference
from block_candidate_model import RawBlockIndex
from factor_class_model import FactorQuery


def posting_graph(n, postings):
    return [n, len(postings)], [(0, 1, [(v, w) for w, row in enumerate(postings) for v in row])]


def two_groups(r, bridge):
    half = r // 2
    postings = [range(r), range(r, 2*r), [*range(half, r), *range(r+half, 2*r)]]
    postings.extend([i] for i in range(2*r))
    if bridge:
        postings.extend([half, b] for b in range(r, r+half))
    return posting_graph(2*r, postings)


class TracedQuery(FactorQuery):
    """Only the test harness keeps a per-pair history."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.history = defaultdict(list)

    def _decide(self, i, j, phase):
        answer = super()._decide(i, j, phase)
        self.history[min(i, j), max(i, j)].append((phase, i, answer))
        return answer


class FactorClassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = Counter()

    @classmethod
    def tearDownClass(cls):
        print("phase 1 checks", dict(cls.audit))

    def check(self, graph, eps, mu, path="A-B-A", **options):
        counts, relations = graph
        rows = full_path_rows(counts, relations, path)
        want = reference(rows, eps, mu)
        index = RawBlockIndex(counts, relations)
        before = index.fingerprint()
        query = TracedQuery(index, path, eps, mu, **options)
        result = query.run()
        self.assertEqual(result, want, (graph, eps, mu, path, options))
        self.assertEqual(index.fingerprint(), before)
        self.audit["queries"] += 1
        if query.capacity == min(4, mu-1) and mu <= 5:
            self.audit["standard_mu_at_most_5"] += 1
        if mu > len(rows):
            self.assertFalse(query.history)
            return query

        e = Fraction(eps)
        p2, q2 = e.numerator**2, e.denominator**2
        candidates = 0
        spill_owned = 0
        first_hits = defaultdict(set)
        valid = set()
        for i, members in enumerate(query.members):
            row = rows[members[0]]
            self.assertEqual(query.degree[i], len(row))
            for v in members:
                self.assertEqual(rows[v], row)
            for j in range(i+1, len(query.members)):
                other = query.members[j][0]
                if other not in row:
                    continue
                a, b = len(row), len(rows[other])
                if min(a,b)*q2 < max(a,b)*p2:
                    continue
                valid.add((i, j))
                candidates += 1
                truth = len(row & rows[other])**2 * q2 >= a*b*p2
                calls = query.history.get((i,j), [])
                self.assertTrue(all(answer == truth for _, _, answer in calls))
                qualification = [src for phase, src, _ in calls if phase == "qualify"]
                self.assertLessEqual(len(qualification), 1)
                self.assertLessEqual(len(calls) - len(qualification), 1)
                owner = qualification[0] if qualification else None
                self.assertEqual(query.owner(i,j), owner)
                if owner is not None and truth:
                    first_hits[owner].add(j if owner == i else i)
                if owner in query.spilled:
                    spill_owned += 1
                else:
                    self.assertLessEqual(len(calls), 1)
                if len(calls) == 2:
                    self.assertEqual(calls[0][0], "qualify")
                    self.assertIn(owner, query.spilled)
        self.assertTrue(query.history.keys() <= valid)
        for i, stored in enumerate(query.saved):
            self.assertLessEqual(len(first_hits[i]), max(0, mu-len(query.members[i])))
            self.assertEqual(i in query.spilled, len(first_hits[i]) > query.capacity)
            self.assertCountEqual(stored, [] if i in query.spilled else first_hits[i])
        self.assertLessEqual(query.stats["peak_saved"], query.capacity * len(query.members))
        total = sum(map(len, query.history.values()))
        rechecks = total - len(query.history)
        self.assertEqual(query.stats["rechecks"], rechecks)
        self.assertEqual(total, sum(query.stats[phase] for phase in ("qualify","connect","border")))
        self.audit["queries_with_overflow"] += bool(query.spilled)
        self.audit["rechecks"] += rechecks
        self.audit["max_row_records"] = max(self.audit["max_row_records"], max(map(len,query.saved)))
        self.assertLessEqual(total, candidates + spill_owned)
        self.assertLessEqual(total, 2*candidates)
        if mu <= 5 and query.capacity == min(4, mu-1):
            self.assertFalse(query.spilled)
            self.assertEqual(rechecks, 0)
            self.assertLessEqual(total, candidates)
        return query

    def test_reference_fixtures(self):
        for f in fixtures():
            with self.subTest(fixture=f["name"]):
                self.check(incidence(f["n"], f["edges"], f.get("duplicate", False)),
                           f["epsilon"], f["mu"], f.get("path", "A-B-A"))
        self.check(posting_graph(0, []), "1", 2)
        self.check(posting_graph(5, []), "1", 3)
        self.check(posting_graph(8, [[0,v] for v in range(1,8)]), "0.5", 3)

    def test_weighted_overlap_and_non_neighbors(self):
        graph = posting_graph(8, [[0,1,2,3,4], [3,4,5]])
        q = self.check(graph, "0.7", 5)
        self.assertEqual(sorted(map(len, q.members)), [1,1,1,2,3])
        self.assertEqual(q.result["roles"], ["core"]*5 + ["border","outlier","outlier"])
        self.check(graph, "0.7", 5, compress=False)
        self.check(posting_graph(4, [[0,1,2],[2,3]]), "0.1", 4)

    def test_weighted_degree_work_on_same_input(self):
        graph = posting_graph(60,[range(50),range(30,60)])
        single = self.check(graph, "0.7", 50, compress=False)
        weighted = self.check(graph, "0.7", 50)
        self.assertEqual(single.result, weighted.result)
        self.assertEqual(weighted.result["roles"], ["core"]*50+["border"]*10)
        self.assertEqual(single.stats["degree_reads"], 50**2+30**2)
        self.assertEqual(weighted.stats["degree_reads"], 2**2+2**2)
        print("same-input degree reads", single.stats["degree_reads"], weighted.stats["degree_reads"])

    def test_bridge_membership_and_hub(self):
        graph = incidence(11, clique(range(5)) + clique(range(5,10)) + [(0,10),(5,10)])
        q = self.check(graph, "0.4", 5)
        self.assertEqual(q.result["memberships"][10], [0,5])
        self.assertEqual(self.check(graph, "0.6", 5).result["roles"][10], "hub")

    def test_real_overflow_core_and_border(self):
        dense = self.check(incidence(7, clique(range(7))), "1", 7)
        self.assertTrue(dense.spilled)
        self.assertTrue(any(len(calls)==2 and calls[1][0]=="connect"
                            for calls in dense.history.values()))
        self.assertTrue(any(i in dense.spilled and j not in dense.spilled and
                            dense.boundary[i]>=j and dense.boundary[j]>=i
                            for i,j in dense.history))
        graph = incidence(9, clique(range(1,8)) + [(0,v) for v in [1,2,3,4,5,8]])
        q = self.check(graph, "0.7", 7)
        self.assertEqual(q.result["memberships"][0], [1])
        self.assertTrue(any(len(calls)==2 and calls[1][0]=="border"
                            for calls in q.history.values()))
        self.assertEqual(self.check(posting_graph(48,[range(47)]),"1",48).stats["peak_saved"],0)

    def test_dynamic_runs_and_quadratic_failure(self):
        for r in (12,24,48):
            slow = self.check(two_groups(r,False), "0.7", 5)
            fast = self.check(two_groups(r,True), "0.7", 5)
            self.assertEqual(slow.stats["connect"], r*r//4)
            self.assertEqual(fast.stats["connect"], 1)
            self.assertGreater(fast.stats["run_merges"], 0)
            self.assertGreater(fast.stats["core_skipped"], fast.stats["core_jumps"])
            print("r", r, "cross-checks (separate/joined)", slow.stats["connect"],
                  fast.stats["connect"], "joined run jumps", fast.stats["core_jumps"],
                  "skipped positions", fast.stats["core_skipped"])

    def test_all_five_vertex_graphs(self):
        edges = list(combinations(range(5),2))
        for mask in range(1<<len(edges)):
            graph = incidence(5, [edge for i, edge in enumerate(edges) if mask & (1<<i)])
            for eps, mu in product(("0.4","0.6","0.8","1"),range(2,7)):
                self.check(graph, eps, mu)
                self.check(graph, eps, mu, compress=False, capacity=1)

    def test_all_four_by_three_incidence_matrices(self):
        cells = list(product(range(4),range(3)))
        for mask in range(1<<len(cells)):
            graph = ([4,3], [(0,1,[pair for i,pair in enumerate(cells) if mask & (1<<i)])])
            for eps,mu in product(("0.5","0.8","1"),(2,3,4)):
                self.check(graph,eps,mu)

    def test_all_small_long_paths(self):
        cells = list(product(range(3),range(2))) + list(product(range(2),range(2)))
        for mask in range(1<<len(cells)):
            edges = [pair for i,pair in enumerate(cells[:6]) if mask & (1<<i)]
            middle = [pair for i,pair in enumerate(cells[6:],6) if mask & (1<<i)]
            graph = ([3,2,2], [(0,1,edges),(1,2,middle)])
            for eps,mu in product(("0.7","1"),(2,3)):
                self.check(graph,eps,mu,"A-B-C-B-A")

    def test_seeded_stress(self):
        rng = random.Random(20261215)
        totals = Counter()
        for case in range(240):
            sizes = [rng.randrange(8,24),rng.randrange(5,18),rng.randrange(4,13)]
            relations = []
            for a,b in [(0,1),(1,2),(2,0)]:
                pairs = [(x,y) for x in range(sizes[a]) for y in range(sizes[b])
                         if rng.random() < (0.09,0.22,0.48)[case%3]]
                relations.append((a,b,pairs+pairs[:3]))
            path = ("A-B-A","B-A-B","A-B-C-B-A","A-B-C-A-C-B-A")[case%4]
            for eps,mu in (("0.5",5),("0.9",7),("1",2)):
                for options in ({}, {"compress":False,"capacity":1}):
                    query = self.check((sizes,relations), eps, mu, path, **options)
                    totals.update({k:v for k,v in query.stats.items() if k != "peak_saved"})
        for key in ("prefix_stops","prefix_resumes","fallback","core_skipped","border_skipped",
                    "qualify","connect","border","overflow_rows","cut_skipped"):
            self.assertGreater(totals[key],0,key)
        print("stress coverage", dict(totals))

    def test_invalid_inputs(self):
        index = RawBlockIndex([2,2], [(0,1,[(0,0)])])
        for path,eps,mu in (("A-B","1",2),("A-C-A","1",2),("A-B-A","0",2),
                            ("A-B-A","1.01",2),("A-B-A","1",1)):
            with self.assertRaises(ValueError):
                FactorQuery(index,path,eps,mu)


if __name__ == "__main__":
    unittest.main()
