"""A9 count-only refinements, evaluated independently of the C++ server audit."""
from v3a9_overlap import OverlapQuery


def union_bounds(evidence):
    """Rows in ownership order: duplicates, certified hits, certified misses.
    The endpoints u and v must already have been removed.
    """
    h=m=0
    for repeat,hit,miss in evidence:
        h=max(hit,h+max(0,hit-repeat))
        m=max(miss,m+max(0,miss-repeat))
    return h,m


class PrefixQuery(OverlapQuery):
    """Preserve scan order. Separate partial-table and cross-table evidence."""
    def __init__(self,*args,policy,**kwargs):
        if policy not in ("counts","terminal","block","chain","both"):
            raise ValueError(policy)
        self.policy=policy
        super().__init__(*args,mode9="counts",**kwargs)

    def scan(self,i,j,p,t):
        if self.policy=="counts":
            return super().scan(i,j,p,t)
        self.activate(i)
        s=self.stats
        partial=self.policy in ("block","both")
        chain=self.policy in ("chain","both")
        allowed=self.degree[j]-t
        # A shared posting always contains u. Its first occurrence belongs
        # to the fresh side, all subsequent occurrences to the repeated side.
        records={} if chain else None
        shared_seen=False
        low=self.guaranteed(j,p.shared)
        missing=0
        if chain:
            for w,c in self.cells[j].items():  # insertion order is ownership order
                repeat=self.mass[w]-1-c.b
                if w in p.shared:
                    records[w]=(repeat-int(shared_seen),self.mass[w]-2,0)
                    shared_seen=True
                else:
                    records[w]=(repeat,0,0)
            s["record_inits"]+=len(records)

        def completed():
            # Only reached when A9 would fall back. All private postings
            # are complete, so reuse their final counts without storing a map.
            seen=False
            for w,c in self.cells[j].items():
                repeat=self.mass[w]-1-c.b
                if w in p.shared:
                    yield repeat-int(seen),self.mass[w]-2,0
                    seen=True
                else:
                    off,hits,misses=self.progress[w]
                    if off!=self.mass[w]:
                        raise AssertionError("incomplete private posting")
                    yield repeat,hits-1,misses

        def combined():
            s["folds"]+=1
            s["fold_cells"]+=len(self.cells[j])
            h,m=union_bounds(records.values() if chain else completed())
            if h+2<low or m<missing or h+m+2>self.degree[j]:
                raise AssertionError("invalid union interval")
            if h+2>=t:
                return True
            if m>allowed:
                return False
            return None

        if chain:
            verdict=combined()
            if verdict is not None:
                s["early_chain"]+=1
                return verdict
        for w in self.witnesses[j]:  # baseline visitation order
            row=self.postings[w]
            length=len(row)
            if w in p.shared:
                self.progress[w]=length,length,0
                continue
            repeat=length-1-self.cells[j][w].b
            off,hits,misses=self.progress.get(w,(0,0,0))
            # Reloading an existing partial prefix must never add its
            # contribution twice. Commit the local increment only at EOF.
            while True:
                if misses>allowed:
                    return False
                if off==length or (partial and off):
                    s["checks"]+=1
                    hit=max(0,hits-1)
                    inc_h=max(0,hit-repeat)
                    inc_m=max(0,misses-repeat)
                    if hits>=t or low+inc_h>=t:
                        s["partial_wins"]+=off<length
                        return True
                    if missing+inc_m>allowed:
                        s["partial_wins"]+=off<length
                        return False
                    if records:
                        records[w]=(repeat,hit,misses)
                    if chain:
                        verdict=combined()
                        if verdict is not None:
                            s["chain_wins"]+=1
                            return verdict
                    if off==length:
                        low+=inc_h
                        missing+=inc_m
                        break
                end=min(length,off+self.chunk)
                while off<end:
                    if row[off] in self.active_row:
                        hits+=1
                    else:
                        misses+=1
                    off+=1
                    s["prefix_reads"]+=1
                self.progress[w]=off,hits,misses
        if self.policy=="terminal":
            verdict=combined()
            if verdict is not None:
                s["terminal_wins"]+=1
                return verdict
        s["fallback"]+=1
        return len(self.active_row & self._neighbors(j))>=t
