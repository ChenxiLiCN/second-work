"""Synthetic A5 model. Keep A4-D's scheduler and its qualification chunk size.
Width zero is an uncompressed, exact reference only. Membership is never
inferred from a group capacity. No projection is persisted across queries.
"""
from heapq import nsmallest
import random

from v3a4_bounds import SourceQuery


def insert(planes,mask):
    for k in range(len(planes)-1,0,-1):
        planes[k] |= planes[k-1] & mask
    planes[0] |= mask


def combine(a,b):
    """Saturated addition of two threshold representations."""
    out = [x|y for x,y in zip(a,b)]
    for k in range(1,len(out)):
        for p in range(k):
            out[k] |= a[p] & b[k-p-1]
    return out


def fails(demands,capacities):
    """Demands sorted ascending, one capacity for each subset size."""
    total = 0
    for x,bound in zip(reversed(demands),capacities):
        total += x
        if total > bound:
            return True
    return False


class CapacityQuery(SourceQuery):
    def __init__(self,index,path,eps,mu,*,method="layer",pair=False,width=0,
                 block_size=8,seed=20261225):
        super().__init__(index,path,eps,mu,mode="D",chunk=32)
        if method not in ("off","count","union","uniform","layer","copies","block"):
            raise ValueError("unsupported row method")
        if width < 0 or block_size < 1:
            raise ValueError("invalid signature or block width")
        self.certified = set()
        self.method = method if mu<=5 else "off"
        self.pair = pair and mu<=5
        self.q = mu-1
        self.size = block_size
        if self.n<mu or (not self.pair and self.method in ("off","count")):
            return
        rng = random.Random(seed)
        self.words = ((width or self.n)+63)//64
        self.tokens = [1 << (rng.randrange(width) if width else u) for u in range(self.n)]
        self.masks = [self.tokens[m[0]] for m in self.members]
        for posting in self.postings:
            mask = 0
            for i in posting:
                mask |= self.tokens[self.members[i][0]]
            for i in posting:
                self.masks[i] |= mask
        self.loss = [d-m.bit_count() for d,m in zip(self.degree,self.masks)]
        self.stats["mask_bytes"] = self.n*self.words*8
        self.stats["build_words"] = self.words*(self.stats["raw_factors"]+self.n)
        if self.method=="block":
            self.blocks = {}
            for w,row in enumerate(self.postings):
                for start in range(0,len(row)-self.size+1,self.size):
                    planes = [0]*(self.q+1)
                    for j in row[start:start+self.size]:
                        insert(planes,self.masks[j])
                    self.blocks[w,start] = planes
            slots = len(self.blocks)*(self.q+1)*self.words
            self.stats["block_bytes"] = 8*slots
            self.stats["block_build_words"] = slots*self.size

    def upper(self,i,j):
        common = (self.masks[i] & self.masks[j]).bit_count()
        return min(self.degree[i],self.degree[j],common+min(self.loss[i],self.loss[j]))

    def _ranges(self,i):
        for w in self.witnesses[i]:
            row = self.postings[w]
            lo,hi = self._window(i,row)
            yield w,row,lo,hi

    def _items(self,i):
        for _,row,lo,hi in self._ranges(i):
            self.stats["group_entries"] += hi-lo
            for k in range(lo,hi):
                if row[k]!=i:
                    yield row[k]

    def _summarize_blocks(self,i):
        # Full aligned blocks only. Boundary fragments use exact posting entries.
        planes = [0]*self.q
        small = []
        for w,row,lo,hi in self._ranges(i):
            # Keep at most q small ranks per posting. Copies are safe here.
            count = 0
            for k in range(lo,hi):
                self.stats["demand_reads"] += 1
                if row[k]!=i:
                    small.append(row[k])
                    count += 1
                    if count==self.q:
                        break
            while lo<hi:
                if lo%self.size==0 and lo+self.size<=hi:
                    block = self.blocks[w,lo]
                    # Only bits of the source mask are queried. Every such bit
                    # has exactly one vote from self in a block containing i.
                    shift = int(row[lo]<=i<=row[lo+self.size-1])
                    planes = combine(planes,block[shift:shift+self.q])
                    self.stats["blocks_used"] += 1
                    self.stats["freq_words"] += self.words*self.q*(self.q+1)//2
                    lo += self.size
                else:
                    j = row[lo]
                    self.stats["group_entries"] += 1
                    if j!=i:
                        insert(planes,self.masks[j])
                        self.stats["fringe_items"] += 1
                        self.stats["freq_words"] += self.words*self.q
                    lo += 1
        return nsmallest(self.q,small),planes

    def group_bounds(self,i):
        if self.method=="block":
            first,planes = self._summarize_blocks(i)
        else:
            items = list(self._items(i)) if self.method=="copies" else set(self._items(i))
            first = nsmallest(self.q,items)
            planes = [0]*(1 if self.method=="union" else self.q)
            for j in items:
                insert(planes,self.masks[j])
            self.stats["frequency_items"] += len(items)
            self.stats["freq_words"] += self.words*len(items)*len(planes)
        demands = [max(0,self._required(i,j)-self.loss[i]) for j in first]
        capacities = []
        total = 0
        for plane in planes:
            total += (plane & self.masks[i]).bit_count()
            capacities.append(total)
        return demands,capacities

    def _proof(self,i):
        if self.method=="count":
            return "row_count" if len(set(self._items(i)))<self.q else None
        r,a = self.group_bounds(i)
        if len(r)<self.q:
            return "row_count"
        if self.method!="uniform" and r[-1]>a[0]:
            return "row_union"
        if self.method=="union":
            return None
        if self.q*r[0]>a[-1]:
            return "row_uniform"
        if self.method!="uniform" and fails(r,a):
            return "row_layer"
        return None

    def _initial_noncore(self):
        small = super()._initial_noncore()
        if self.method!="off":
            for i in range(self.n):
                if i in small or i in self.core:
                    continue
                self.stats["tested"] += 1
                reason = self._proof(i)
                if reason:
                    self.certified.add(i)
                    self.stats[reason] += 1
        # No fictitious pair decisions, cuts, records or exhausted rows.
        return small | self.certified

    def _decide(self,i,j,phase):
        if self.pair:
            t = self._required(i,j)
            pending = t>2
            if pending and phase=="qualify":
                # Preserve every cheap A4-D decision before charging the mask.
                p = self.current
                pending = (p.lower<t<=p.upper and p.s+p.x+p.y<t and
                           not p.contained and p.max_missing>self.degree[j]-t)
            if pending:
                self.stats["pair_tests"] += 1
                self.stats["pair_words"] += self.words
                if self.upper(i,j)<t:
                    self.stats[phase] += 1
                    self.stats["pair_no"] += 1
                    self.stats["qual_no" if phase=="qualify" else "late_no"] += 1
                    return False
        return super()._decide(i,j,phase)
