"""A6 deterministic pair filters for the local A4-D verifier.
No pair history or projected graph. Counters model logical words, not time.
"""
from typing import NamedTuple
import random

from v3a4_bounds import SourceQuery


FIXED = {"A5-64":64, "A5-256":256, "A5-1024":1024, "old64":64, "old256":256,
         "full256":256, "gate256":256}
MODES = ("A5-64","A5-256","A5-1024","A6-A","A6-B","A6-C","A6-D")
DIAGNOSTICS = ("fold","pre","cap","old64","old256","full256","gate256")


def tier(degree,threshold):
    """Optimistic equal-degree, two-common-member sizing. Never decides a pair."""
    for width in (64,256,1024):
        q = 1-1/width
        if width*q**degree*(1-q**max(0,degree-2)) >= degree-threshold+1:
            return width
    return 0


def fold(mask,width,target):
    while width>target:
        width //= 2
        mask = (mask | (mask>>width)) & ((1<<width)-1)
    return mask


def mismatch(a,wa,b,wb):
    """Count native occupied bins with an empty parent at the other endpoint."""
    if wa==wb:
        return (a & ~b).bit_count(), (b & ~a).bit_count(), bool(a & b)
    if wa<wb:
        y,x,any_shared = mismatch(b,wb,a,wa)
        return x,y,any_shared
    coarse = fold(a,wa,wb)
    repeated = b
    while wb<wa:
        repeated |= repeated << wb
        wb *= 2
    return (a & ~repeated).bit_count(), (b & ~coarse).bit_count(), bool(coarse & b)


def contribution(t,a,b):
    return t,min(t,a),min(t,b),min(t,a,b)


def capacity(terms,u,v):
    t = cu = cv = both = 0
    for size,a,b,c in terms:
        t += size
        cu += a
        cv += b
        both += c
    return min(t,cu+u,cv+v,both+u+v)


class Signature(NamedTuple):
    width: int
    parts: tuple
    occupied: tuple
    loss: int
    raw: tuple
    low: tuple
    residual: int


class FilterQuery(SourceQuery):
    def __init__(self,index,path,epsilon,mu,*,variant,groups=4,seed=20261225,
                 widths=None,hashes=None):
        if variant not in MODES+DIAGNOSTICS:
            raise ValueError("unknown A6 test mode")
        super().__init__(index,path,epsilon,mu,mode="D",chunk=32)
        self.variant = variant
        self.use_filter = mu<=5 and self.n>=mu
        if not self.use_filter:
            return
        self.partition = variant in ("A6-B","A6-C","A6-D","pre","full256","gate256")
        self.simple = variant=="A6-B"
        self.groups = groups if self.partition else 1
        if self.groups<=0 or self.groups & (self.groups-1):
            raise ValueError("groups must be a power of two")
        rng = random.Random(seed)
        # Original IDs, never ranks. Same 1024-way draw at every nested width.
        domain = FIXED[variant] if variant in ("old64","old256") else 1024
        self.hashes = hashes if hashes is not None else [rng.randrange(domain) for _ in range(self.n)]
        self.codes = [self.hashes[m[0]] for m in self.members]
        self.widths = []
        by_degree = {}
        for i,d in enumerate(self.degree):
            if widths is not None:
                width = widths[self.members[i][0]]
            elif variant in FIXED:
                width = FIXED[variant]
            else:
                if d not in by_degree:
                    by_degree[d] = tier(d,self._required(i,i))
                width = by_degree[d]
                if not width and variant=="cap":
                    width = 1024
            if width<0 or width & (width-1) or width%self.groups:
                raise ValueError("nested widths required")
            self.widths.append(width)
            self.stats["n"+str(width)] += 1
        self.stats["tier_lookups"] = len(by_degree)
        self._build()

    def _build(self):
        g = self.groups
        parts = [[0]*g for _ in range(self.n)]
        raw = [[0]*g for _ in range(self.n)] if self.partition else None
        full = self.partition and not self.simple
        owned = [[0]*g for _ in range(self.n)] if full else None
        largest = [[0]*g for _ in range(self.n)] if full else None
        for w,row in enumerate(self.postings):
            if not row:
                continue
            top = max(self.widths[i] for i in row)
            if not top:
                continue
            table,counts,assigned = [0]*g,[0]*g,[0]*g
            for i in row:
                # Always include skipped members when building other signatures.
                h = self.codes[i]
                k = h%g
                table[k] |= 1<<((h%top)//g)
                if self.partition:
                    counts[k] += 1
                    if full and self.assignment[i]==w:
                        assigned[k] += 1
            self.stats["set_bits"] += len(row)
            folded = {top:table}
            for i in row:
                b = self.widths[i]
                if not b:
                    continue
                if b not in folded:
                    folded[b] = [fold(x,top//g,b//g) for x in table]
                    self.stats["fold_words"] += (top-b+63)//64
                self.stats["or_words"] += (b+63)//64
                for k,t in enumerate(folded[b]):
                    parts[i][k] |= t
                    if self.partition:
                        raw[i][k] += counts[k]
                        if full:
                            owned[i][k] += assigned[k]
                            largest[i][k] = max(largest[i][k],counts[k])
                if self.partition:
                    self.stats["build_cells"] += g
        self.signatures = []
        for i,b in enumerate(self.widths):
            if not b:
                self.signatures.append(None)
                continue
            s = self.stats
            s["mask_bytes"] += (b+7)//8
            s["build_words"] += (b+63)//64
            h = self.codes[i]
            parts[i][h%g] |= 1<<((h%b)//g)
            occ = tuple(x.bit_count() for x in parts[i])
            loss = self.degree[i]-sum(occ)
            low = occ
            if self.partition:
                # If W is empty this adds the isolated singleton.
                raw[i][h%g] -= len(self.witnesses[i])-1
                if full:
                    low = tuple(max(x,y,z) for x,y,z in zip(occ,owned[i],largest[i]))
                s["header_bytes"] += g*(6 if self.simple else 10)
            self.signatures.append(Signature(b,tuple(parts[i]),occ,loss,
                                   tuple(raw[i]) if self.partition else (),
                                   low,self.degree[i]-sum(low)))
        self.stats["build_words"] += self.stats["or_words"]+self.stats["fold_words"]

    def mixed(self,i,j,coarse=False):
        a,b = self.signatures[i],self.signatures[j]
        wa,wb = a.width//self.groups,b.width//self.groups
        na = nb = 0
        for x,y in zip(a.parts,b.parts):
            if coarse:
                w = min(wa,wb)
                x,y = fold(x,wa,w),fold(y,wb,w)
                u,v,_ = mismatch(x,w,y,w)
            else:
                u,v,_ = mismatch(x,wa,y,wb)
            na += u
            nb += v
        return min(self.degree[i]-na,self.degree[j]-nb)

    def _term(self,i,j,copies,g,m,n,shared):
        if not shared:
            return (0,0,0,0)
        a,b = self.signatures[i],self.signatures[j]
        # Deduct the OTHER endpoint's redundant copies before applying loss.
        ha = min(a.occupied[g]+a.loss,
                 a.raw[g]-(copies-1)*(self.codes[j]%self.groups==g))
        hb = min(b.occupied[g]+b.loss,
                 b.raw[g]-(copies-1)*(self.codes[i]%self.groups==g))
        t = min(ha-m,hb-n)
        if self.simple:
            return t,0,0,0
        return contribution(t,a.low[g]-m,b.low[g]-n)

    def _actual(self,i,j,copies,g):
        a,b = self.signatures[i],self.signatures[j]
        m,n,shared = mismatch(a.parts[g],a.width//self.groups,b.parts[g],b.width//self.groups)
        return m,n,self._term(i,j,copies,g,m,n,shared)

    def bound(self,i,j,copies,simple=False):
        a,b = self.signatures[i],self.signatures[j]
        if not self.partition:
            return self.mixed(i,j)
        terms = []
        mx = my = 0
        for g in range(self.groups):
            m,n,term = self._actual(i,j,copies,g)
            mx += m
            my += n
            terms.append(term)
        if self.simple or simple:
            return min(sum(t[0] for t in terms),self.degree[i]-mx,self.degree[j]-my)
        return capacity(terms,a.residual,b.residual)

    def _envelope(self,i,j,copies,g):
        a,b = self.signatures[i],self.signatures[j]
        w = min(a.width,b.width)
        ka,kb = a.width//w,b.width//w
        size = w//self.groups
        x,y = a.occupied[g],b.occupied[g]
        p,q = (x+ka-1)//ka,(y+kb-1)//kb
        hi,hj = self.codes[i]%w,self.codes[j]%w
        endpoints = int(hi%self.groups==g)+int(hi!=hj and hj%self.groups==g)
        forced = max(p+q-size,endpoints)
        m = min(x-forced,ka*(size-q))
        n = min(y-forced,kb*(size-p))
        low = self._term(i,j,copies,g,m,n,forced>0)
        high = self._term(i,j,copies,g,0,0,x>0 and y>0)
        return low,high

    def _charge(self,i,j,parts):
        # Packed consecutive groups. A first access charges a whole 64-bit word.
        self.stats["parts_read"] += parts
        self.stats["mask_words"] += sum(((self.widths[x]//self.groups)*parts+63)//64
                                        for x in (i,j))

    def gated(self,i,j,copies,t,record=None):
        a,b = self.signatures[i],self.signatures[j]
        g = self.groups
        s = self.stats
        pairs = [self._envelope(i,j,copies,k) for k in range(g)]
        s["header_cells"] += g
        low,high = map(list,zip(*pairs))
        for step in range(g+1):
            lo = capacity(low,a.residual,b.residual)
            hi = capacity(high,a.residual,b.residual)
            s["bound_evals"] += 2
            if record is not None:
                record.append((lo,hi))
            if hi<t or lo>=t:
                if not step:
                    s["header_no" if hi<t else "header_skip"] += 1
                elif step<g:
                    s["early_no" if hi<t else "early_skip"] += 1
                self._charge(i,j,step)
                return hi<t
            if step==g:
                raise AssertionError("completed envelopes differ")
            if self.variant=="pre":
                self._charge(i,j,g)
                s["bound_evals"] += 1
                return self.bound(i,j,copies)<t
            low[step] = high[step] = self._actual(i,j,copies,step)[2]

    def _decide(self,i,j,phase):
        if not self.use_filter:
            return super()._decide(i,j,phase)
        t = self._required(i,j)
        pending = t>2
        copies = 1
        if pending and phase=="qualify":
            p = self.current
            pending = (p.lower<t<=p.upper and p.s+p.x+p.y<t and
                       not p.contained and p.max_missing>self.degree[j]-t)
            copies = len(p.shared)
        if pending:
            s = self.stats
            s["requests"] += 1
            a,b = self.signatures[i],self.signatures[j]
            if not a or not b:
                s["no_mask"] += 1
            else:
                s["mixed_pairs"] += a.width!=b.width
                if self.variant in ("A6-D","pre","gate256"):
                    reject = self.gated(i,j,copies,t)
                else:
                    self._charge(i,j,self.groups)
                    if self.partition:
                        s["header_cells"] += self.groups
                    s["bound_evals"] += 1
                    if self.variant=="fold":
                        reject = self.mixed(i,j,True)<t
                    else:
                        reject = self.bound(i,j,copies)<t
                if reject:
                    s["pruned"] += 1
                    s[phase] += 1
                    s["pruned_"+phase] += 1
                    return False
        return super()._decide(i,j,phase)
