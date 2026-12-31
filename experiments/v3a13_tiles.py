"""Lossless A13 build using sparse 64-bit chunks of equal-weight classes."""
from collections import defaultdict
from fractions import Fraction
from math import isqrt

from v3a13_certificate import Certificate,Stream
from v3a13_prune import Snapshot


def tiled(rows,maximum,*,width=32,owner=True,prune=False,hybrid=False,audit=False):
    if not 1<=width<=64:
        raise ValueError("block width must be 1..64")
    ids={}
    groups=[]
    factors=[]
    for x,row in enumerate(rows):
        key=frozenset(row)
        if key and key in ids:
            groups[ids[key]].append(x)
        else:
            ids[key]=len(groups)
            groups.append([x])
            factors.append(key)
    n=len(groups)
    weights=list(map(len,groups))
    width=min(width,max(1,n//2))
    tables=defaultdict(list)
    for i,row in enumerate(factors):
        for w in row:
            tables[w].append(i)
    sizes={w:sum(weights[i] for i in table) for w,table in tables.items()}

    def order(i):
        parent=min(factors[i],key=lambda w:(-sizes[w],w)) if factors[i] and owner else -1
        return weights[i],parent,i

    # Coordinates are local to the packing. Do not change original class IDs
    # or the block schedule. Each chunk contains a single multiplicity.
    coords=[None]*n
    members=[]
    mass=[]
    for i in sorted(range(n),key=order):
        if not members or len(members[-1])==64 or mass[-1]!=weights[i]:
            members.append([])
            mass.append(weights[i])
        coords[i]=(len(members)-1,1<<len(members[-1]))
        members[-1].append(i)
    packed={}
    for w,table in tables.items():
        chunks=defaultdict(int)
        for i in table:
            b,bit=coords[i]
            chunks[b]|=bit
        if not hybrid or 3*len(chunks)<len(table):
            packed[w]=tuple(chunks.items())
    stream=Stream(weights,maximum)
    s=stream.stats
    s.update(classes=n,raw_items=sum(map(len,tables.values())),chunks=sum(map(len,packed.values())),
             tiles=len(members))
    s["packed_postings"]=len(packed)
    s["raw_postings"]=len(tables)-len(packed)
    s["raw_left"]=sum(len(vs) for w,vs in tables.items() if w not in packed)
    s["payload"]=4*s["raw_left"]+12*s["chunks"]

    def expand(i):
        out=defaultdict(int)
        b,bit=coords[i]
        out[b]=bit
        for w in factors[i]:
            if w in packed:
                s["posting_chunks"]+=len(packed[w])
                for b,bits in packed[w]:
                    out[b]|=bits
            else:
                s["raw_reads"]+=len(tables[w])
                for x in tables[w]:
                    b,bit=coords[x]
                    out[b]|=bit
        return dict(out)

    degree=[]
    for i in range(n):
        row=expand(i)
        s["degree_chunks"]+=len(row)
        degree.append(sum(bits.bit_count()*mass[b] for b,bits in row.items()))
    snap=None
    since=0
    for first in range(0,n,width):
        stop=min(first+width,n)
        left=[expand(i) for i in range(first,stop)]
        requested=defaultdict(int)
        for i,row in enumerate(left,first):
            for b,bits in row.items():
                while bits:
                    bit=bits&-bits
                    bits-=bit
                    j=members[b][bit.bit_length()-1]
                    if i<j:
                        requested[j]|=1<<(i-first)
        for j,request in requested.items():
            right=left[j-first] if j<stop else None
            while request:
                bit=request&-request
                request-=bit
                i=first+bit.bit_length()-1
                s["candidates"]+=1
                if prune and since>=n:
                    snap=Snapshot(stream,s)
                    since=0
                denom=degree[i]*degree[j]
                if factors[i]<=factors[j] or factors[j]<=factors[i]:
                    common=min(degree[i],degree[j])
                    s["containment"]+=1
                else:
                    bound=snap.bound(i,j) if snap else 0
                    if snap:
                        s["lookups"]+=1
                    cap=isqrt(bound.numerator*denom//bound.denominator)
                    if min(degree[i],degree[j])<=cap:
                        s["degree_skip"]+=1
                        continue
                    if right is None:
                        right=expand(j)
                        s["right_builds"]+=1
                    a,b=left[i-first],right
                    common=degree[i]
                    if len(a)>len(b):
                        a,b=b,a
                        common=degree[j]
                    for pos,(idx,word) in enumerate(a.items(),1):
                        s["chunk_probes"]+=1
                        common-=(word&~b.get(idx,0)).bit_count()*mass[idx]
                        if bound and common<=cap:
                            s["partial_skip" if pos<len(a) else "final_skip"]+=1
                            break
                    if bound and common<=cap:
                        if audit:
                            real=sum((x&b.get(k,0)).bit_count()*mass[k] for k,x in a.items())
                            assert Fraction(real*real,denom)<=bound
                        continue
                stream.add(i,j,Fraction(common*common,denom))
                since+=1
    top,forest,s=stream.finish()
    out=Certificate(maximum,groups,list(tables.values()),top,forest).pack()
    s["stored_edges"]=len(out.edges)
    return out,s
