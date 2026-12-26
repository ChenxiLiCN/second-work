"""Paired work-count study on the exact input sequence of A5."""
from collections import Counter, defaultdict
import csv
import os
from pathlib import Path
import unittest

from audit_semantics import full_path_rows, reference
from block_candidate_model import RawBlockIndex
from test_v3a5_capacity import D, paired
from test_v3a6_bounds import Trace
from v3a6_bounds import MODES, DIAGNOSTICS


FIELDS = """inputs targets raw_factors qualify connect border predicate_total predicate_qualify
predicate_connect predicate_border prefix_reads q_reads fallback q_exact activations active_visits
fallback_visits requests no_mask mixed_pairs pruned pruned_qualify pruned_connect pruned_border
n0 n64 n256 n1024 tier_lookups mask_bytes header_bytes set_bits or_words fold_words build_words
build_cells mask_words header_cells parts_read bound_evals header_no header_skip early_no early_skip""".split()


class Paired(unittest.TestCase):
    def test_compare(self):
        totals = defaultdict(Counter)
        diagnostics = Counter()
        for group,graph,eps,mu,path in paired():
            index = RawBlockIndex(*graph)
            fingerprint = index.fingerprint()
            rows = full_path_rows(*graph,path)
            truth = reference(rows,eps,mu)
            base = D(index,path,eps,mu,mode="D",chunk=32)
            self.assertEqual(base.run(),truth)
            records = {}
            def account(label,q):
                s = totals[group,eps,mu,label]
                s.update(q.stats)
                s["inputs"] += 1
                s["targets"] += q.n
            account("A4-D",base)
            for mode in MODES+DIAGNOSTICS:
                q = Trace(index,path,eps,mu,variant=mode)
                self.assertEqual(q.run(),truth,(group,eps,mu,path,mode))
                self.assertEqual(q.trace,base.trace)
                if q.n>=mu:
                    self.assertEqual((q.boundary,q.saved,q.spilled,q.exhausted),
                                     (base.boundary,base.saved,base.spilled,base.exhausted))
                s = q.stats
                self.assertEqual(s["predicate_total"]+s["pruned"],base.stats["predicate_total"])
                if q.use_filter:
                    self.assertEqual(s["requests"],base.stats["predicate_total"])
                    self.assertEqual(len(q.rejected),s["pruned"])
                    for phase in ("qualify","connect","border"):
                        self.assertEqual(s["predicate_"+phase]+s["pruned_"+phase],
                                         base.stats["predicate_"+phase])
                    self.assertEqual(sum(s["n"+str(b)] for b in (0,64,256,1024)),q.n)
                else:
                    self.assertFalse(q.rejected)
                    self.assertEqual(s["prefix_reads"],base.stats["prefix_reads"])
                records[mode] = q.rejected,s
                account(mode,q)
                diagnostics["variants"] += 1
                diagnostics["trace_checks"] += len(q.trace)
            for weak,strong in (("fold","A6-A"),("A6-A","A6-B"),("A6-B","A6-C"),
                                ("A5-64","A5-256"),("A5-256","A5-1024"),
                                ("A5-256","full256"),("A6-A","cap"),("cap","A5-1024")):
                self.assertTrue(records[weak][0] <= records[strong][0],(group,mode,weak,strong))
            for fixed,gated in (("A6-C","A6-D"),("A6-C","pre"),("full256","gate256")):
                self.assertEqual(records[fixed][0],records[gated][0])
                for field in ("prefix_reads","predicate_total","fallback","active_visits",
                              "fallback_visits","activations"):
                    self.assertEqual(records[fixed][1][field],records[gated][1][field])
                self.assertLessEqual(records[gated][1]["mask_words"],records[fixed][1]["mask_words"])
            self.assertEqual(index.fingerprint(),fingerprint)
            diagnostics["inputs"] += 1
        self.assertEqual(diagnostics["inputs"],820)
        self.assertEqual(len(totals),20*(1+len(MODES)+len(DIAGNOSTICS)))
        print("paired audit",dict(diagnostics))
        if os.getenv("A6_CSV"):
            with Path(os.environ["A6_CSV"]).open("w",newline="",encoding="utf-8") as stream:
                out = csv.writer(stream)
                out.writerow(["group","epsilon","mu","mode",*FIELDS])
                for key,s in sorted(totals.items()):
                    out.writerow([*key,*(s[k] for k in FIELDS)])


if __name__=="__main__":
    unittest.main()
