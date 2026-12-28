"""A9 proof model on the fixed no_endpoint control. Only qualification changes.
'fixed' delegates to A4-D plus 1024 bits. 'exact' is an unbounded reference.
"""
from typing import NamedTuple
from v3a6_bounds import FilterQuery


class Cell(NamedTuple):
    b: int
    ids: tuple | None
    duplicate: bool


def interval(n,b,hits):
    # The posting excludes the already counted target v.
    return max(0,b-(n-hits)),min(b,hits)


def batch(q,active,targets,*,reverse=True):
    """Exact hit counts via target bit positions. No self correction for isolated rows:
    caller supplies adjacent non-self candidates only. This is an algebra check.
    """
    if len(targets)>64 or len(set(targets))!=len(targets):
        raise ValueError("batch requires at most 64 distinct candidates")
    masks={}
    for k,j in enumerate(targets):
        for w in q.witnesses[j]:
            masks[w]=masks.get(w,0) | (1<<k)
    def contributions():
        if reverse:
            for x in active:
                bits=0
                for w in q.witnesses[x]:
                    bits |= masks.get(w,0)
                yield bits
        else:
            flags={}
            for w,word in masks.items():
                for x in q.postings[w]:
                    if x in active:
                        flags[x]=flags.get(x,0)|word
            yield from flags.values()

    planes=[]
    for bits in contributions():
        # Add one per set bit, once per different x.
        d=0
        while bits:
            if d==len(planes):
                planes.append(0)
            planes[d],bits=planes[d]^bits,planes[d]&bits
            d+=1
    return [sum(((layer>>k)&1)<<d for d,layer in enumerate(planes))
            for k in range(len(targets))]


class OverlapQuery(FilterQuery):
    def __init__(self,index,path,eps,mu,*,mode9="counts",hashes=None):
        if mode9 not in ("fixed","two","counts","skip0","ids1","ids2","ids4","exact",
                         "lazy0","lazy4","right4"):
            raise ValueError("unknown A9 control")
        super().__init__(index,path,eps,mu,variant="A5-1024",hashes=hashes)
        self.method=mode9 if self.use_filter else "fixed"
        if self.method=="fixed":
            return
        self.limit=None if mode9=="exact" else int(mode9[-1]) if mode9[-1].isdigit() else 0
        self.cells=[{} for _ in self.witnesses]
        self.collecting=False
        if mode9 not in ("lazy0","lazy4","right4"):
            for j,row in enumerate(self.witnesses):
                if row and (mode9!="two" or len(row)<=2):
                    self._build_row(j,False)

    def _build_row(self,j,fused):
        order=sorted(self.witnesses[j],key=lambda w:(-self.mass[w],w))
        seen={j}
        cells=self.cells[j]
        read_key="fused_entries" if fused else "metadata_reads"
        self.stats["rows_built"]+=1
        for pos,w in enumerate(order):
            n=self.mass[w]-1
            if pos==0:
                cell=Cell(n,(),True)
                if fused or len(order)>2 or (len(order)==2 and self.limit!=0):
                    seen.update(self.postings[w])
                    self.stats[read_key]+=self.mass[w]
            elif not fused and len(order)==2 and self.limit==0:
                cell=Cell(self.degree[j]-self.mass[order[0]],None,False)
            else:
                self.stats[read_key]+=self.mass[w]
                fresh,old=[],[]
                b=0
                for x in self.postings[w]:
                    if x==j:
                        continue
                    if x in seen:
                        if self.limit is None or len(old)<self.limit:
                            old.append(x)
                    else:
                        seen.add(x)
                        b+=1
                        if self.limit is None or len(fresh)<self.limit:
                            fresh.append(x)
                duplicate=n-b<b
                short=old if duplicate else fresh
                ids=tuple(short) if self.limit is None or min(b,n-b)<=self.limit else None
                cell=Cell(b,ids,duplicate)
                if ids is not None:
                    self.stats["ids"]+=len(ids)
            cells[w]=cell
            self.stats["cells"]+=1
            self.stats["zero_cells"]+=cell.b==0
        self.stats["fields"]+=max(0,len(order)-2)
        if fused and len(seen)!=self.degree[j]:
            raise AssertionError("incomplete construction")
        return seen

    def _neighbors(self,i):
        if (self.method in ("lazy0","lazy4","right4") and self.collecting
                and not self.cells[i] and (self.method!="right4" or self.active!=i)):
            return self._build_row(i,True)
        return super()._neighbors(i)

    def guaranteed(self,j,common):
        return 1+sum(self.cells[j][w].b for w in common)

    def evidence(self,i,j,shared):
        p=super().evidence(i,j,shared)._replace(x=0,y=0)
        if self.method!="fixed" and self.cells[j]:
            p=p._replace(lower=max(p.lower,self.guaranteed(j,p.shared)))
        return p

    def _decide(self,i,j,phase):
        self.collecting=phase=="qualify"
        if phase=="qualify" and self.method!="fixed" and self.cells[j]:
            p=self.current
            t=self._required(i,j)
            largest=max(self.mass[w] for w in p.shared)
            if (max(2,largest,p.s)<t<=p.lower and not p.contained and
                    p.max_missing>self.degree[j]-t):
                self.stats["initial_wins"]+=1
        value=super()._decide(i,j,phase)
        self.collecting=False
        return value

    def refine(self,j,w,hits,active):
        c=self.cells[j][w]
        if c.ids is None:
            raise ValueError("unavailable ID list")
        self.stats["id_probes"]+=len(c.ids)
        self.stats["refinements"]+=1
        value=sum(x in active for x in c.ids)
        return hits-value if c.duplicate else value

    def scan(self,i,j,p,t):
        if self.method=="fixed" or not self.cells[j]:
            return super().scan(i,j,p,t)
        self.activate(i)
        self.stats["cell_queries"]+=1
        allowed=self.degree[j]-t
        lo=self.guaranteed(j,p.shared)
        hi=self.degree[j]
        residual=[]
        s=self.stats
        for w in self.witnesses[j]:
            row=self.postings[w]
            length=len(row)
            s["table_checks"]+=1
            offset,hits,misses=self.progress.get(w,(0,0,0))
            if w in p.shared:
                s["shared_saved"]+=length-offset
                s["shared_shortcuts"]+=1
                self.progress[w]=length,length,0
                continue
            c=self.cells[j][w]
            if not c.b and self.method=="skip0":
                s["zero_bypassed"]+=1
                continue
            s["visited_private"]+=1
            if misses>allowed:
                return False
            if offset==length:
                s["reused_table"]+=1
            if 0<offset<length:
                s["prefix_resumes"]+=1
            while offset<length and misses<=allowed:
                end=min(length,offset+self.chunk)
                while offset<end:
                    if row[offset] in self.active_row:
                        hits+=1
                    else:
                        misses+=1
                    offset+=1
                    s["prefix_reads"]+=1
            self.progress[w]=offset,hits,misses
            if misses>allowed:
                s["prefix_stops"]+=offset<length
                return False
            if hits>=t:
                return True
            # Only complete private postings reach this line. v is one hit.
            low,high=interval(length-1,c.b,hits-1)
            lo+=low
            hi-=c.b-high
            if lo>=t:
                return self.finish("tightened_yes",True)
            if hi<t:
                return self.finish("tightened_no",False)
            if low<high and c.ids is not None:
                residual.append((w,hits-1,low,high))
        # Do not spend any ID probes on pairs that the counts already decide.
        for w,hits,low,high in residual:
            value=self.refine(j,w,hits,self.active_row)
            lo+=value-low
            hi-=high-value
            if lo>=t or hi<t:
                s["saved_by_ids"]+=1
                return lo>=t
        s["fallback"]+=1
        return len(self.active_row & self._neighbors(j))>=t
