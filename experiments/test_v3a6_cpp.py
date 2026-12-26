"""Optional C++ versus Python mask decisions on identical bucket mappings."""
import os
from pathlib import Path
import random
import tempfile
import unittest

from audit_semantics import (cluster_part, execute, full_path_rows, read_result, read_roles,
                             reference, write_hin)
from block_candidate_model import RawBlockIndex
from run_server_ordered_v2 import A6_PROGRAMS, check_a6_counts, fields, validate
from v3a6_bounds import FilterQuery, MODES


def bucket(i):
    x = (i+20261225) & 0xffffffff
    x = ((x ^ (x>>16))*0x7feb352d) & 0xffffffff
    x = ((x ^ (x>>15))*0x846ca68b) & 0xffffffff
    return (x ^ (x>>16)) & 1023


@unittest.skipUnless(os.getenv("V3A6_BIN_DIR"),"requires all six A6 suite binaries")
class MaskParity(unittest.TestCase):
    def test_same_mapping(self):
        binaries = Path(os.environ["V3A6_BIN_DIR"])
        ext = ".exe" if os.name=="nt" else ""
        modes = dict(zip(list(A6_PROGRAMS)[1:],MODES))
        rng = random.Random(20261225)
        covered = set()
        for k in (3,6,12):
            n = 160
            pairs = [(x,w) for x in range(n) for w in rng.sample(range(64),k)]
            graph = ([n,64],[(0,1,pairs+pairs[:4])])
            signatures = [bucket(i) for i in range(n)]
            raw = RawBlockIndex(*graph)
            with tempfile.TemporaryDirectory() as tmp:
                case = Path(tmp)
                write_hin(case/"raw",*graph)
                bri = case/"graph.bri"
                builder = "bri_build_index" if k==6 else "bri_build_core_index"
                execute([binaries/(builder+ext),case/"raw",bri],case/"build.log")
                for eps in ("0.5","0.9"):
                    truth = reference(full_path_rows(*graph,"A-B-A"),eps,5)
                    records = []
                    for label,name in A6_PROGRAMS.items():
                        log,out = case/(label+eps+".log"),case/(label+eps)
                        execute([binaries/(name+ext),bri,"A-B-A",eps,5,out],log)
                        m = dict(fields(log),status=0,max_rss_kb="1")
                        r = validate(label,m,"v3a6")
                        records.append(dict(variant=label,**r))
                        self.assertEqual(read_result(out/f"result-{eps}-5.txt",n),cluster_part(truth))
                        roles = read_roles(out/f"roles-{eps}-5.txt",n)
                        self.assertEqual(roles["roles"],truth["roles"])
                        self.assertEqual(roles["memberships"],truth["memberships"])
                        if label not in modes:
                            continue
                        q = FilterQuery(raw,"A-B-A",eps,5,variant=modes[label],hashes=signatures)
                        self.assertEqual(q.run(),truth)
                        mapping = {"rejects":"pruned","mixed":"mixed_pairs","skipped":"no_mask",
                                   "read_words":"mask_words","data_bytes":"mask_bytes",
                                   "build_entries":"set_bits","partition_updates":"build_cells"}
                        mapping.update({p+"_rejects":"pruned_"+p for p in ("qualify","connect","border")})
                        mapping.update({"rows"+w:"n"+w for w in ("0","64","256","1024")})
                        for suffix,key in mapping.items():
                            self.assertEqual(r["mask_"+suffix],q.stats[key],(k,eps,label,key))
                        if r["mask_rejects"]:
                            covered.add(label)
                    check_a6_counts(records)
        self.assertEqual(covered,set(modes))


if __name__=="__main__":
    unittest.main()
