"""A13 selective construction. Proof model, no retained all-edge score list."""
from collections import defaultdict
from fractions import Fraction
from math import isqrt

from v3a13_certificate import Certificate, Stream, reduce_forest


class Snapshot:
    """Bottleneck capacities of the current graph at its largest supported mu."""
    def __init__(self,stream,stats):
        n=stream.n
        stream.flush()
        gamma=[]
        for i,row in enumerate(stream.top):
            if stream.weights[i]>=stream.maximum:
                gamma.append(1)
            elif stream.weights[i]+sum(stream.weights[j] for _,j in row)>=stream.maximum:
                gamma.append(row[-1][0])
            else:
                gamma.append(0)
        # Duplicate directions of protected edges are harmless for Kruskal.
        edges=list(stream.forest)
        for i,row in enumerate(stream.top):
            for s,j in row:
                w=min(s,gamma[i],gamma[j])
                if w:
                    edges.append((w,min(i,j),max(i,j)))
        # Every residual edge already has weight <= both gamma values.
        assert all(s<=min(gamma[i],gamma[j]) for s,i,j in stream.forest)
        stats["snapshots"]+=1
        stats["snapshot_sort"]+=len(edges)
        adj=[[] for _ in range(n)]
        for s,i,j in reduce_forest(n,edges):
            adj[i].append((j,s))
            adj[j].append((i,s))
        self.root=[-1]*n
        self.depth=[0]*n
        self.up=[list(range(n))]
        self.low=[[1]*n]
        for i in range(n):
            if self.root[i]!=-1:
                continue
            self.root[i]=i
            stack=[i]
            while stack:
                u=stack.pop()
                for v,w in adj[u]:
                    if self.root[v]!=-1:
                        continue
                    self.root[v]=i
                    self.up[0][v]=u
                    self.low[0][v]=w
                    self.depth[v]=self.depth[u]+1
                    stack.append(v)
        for _ in range(1,max(self.depth,default=0).bit_length()):
            up,low=self.up[-1],self.low[-1]
            self.up.append([up[x] for x in up])
            self.low.append([min(low[i],low[x]) for i,x in enumerate(up)])
        stats["jump_entries"]+=n*len(self.up)

    def bound(self,u,v):
        if self.root[u]!=self.root[v]:
            return 0
        value=1
        if self.depth[u]<self.depth[v]:
            u,v=v,u
        diff=self.depth[u]-self.depth[v]
        for k in range(diff.bit_length()):
            if diff>>k&1:
                value=min(value,self.low[k][u])
                u=self.up[k][u]
        if u==v:
            return value
        for up,low in zip(reversed(self.up),reversed(self.low)):
            if up[u]!=up[v]:
                value=min(value,low[u],low[v])
                u,v=up[u],up[v]
        return min(value,self.low[0][u],self.low[0][v])


def selective(rows,maximum,*,width=32,refresh=None,bits=64,audit=False):
    if not 1<=width<=64 or bits not in (0,64,256,1024):
        raise ValueError("invalid parameters")
    classes={}
    members=[]
    factors=[]
    for u,raw in enumerate(rows):
        signature=frozenset(raw)
        if signature and signature in classes:
            members[classes[signature]].append(u)
        else:
            classes[signature]=len(members)
            members.append([u])
            factors.append(signature)
    n=len(members)
    width=min(width,max(1,n//2))
    interval=max(1,n) if refresh is None else refresh
    if interval<=0:
        raise ValueError("refresh must be positive")
    weights=list(map(len,members))
    posts=defaultdict(list)
    for i,fac in enumerate(factors):
        for w in fac:
            posts[w].append(i)
    engine=Stream(weights,maximum)
    stats=engine.stats

    def neighbors(i,check=False):
        result={i}
        for w in factors[i]:
            if not check:
                stats["posting_reads"]+=len(posts[w])
            result.update(posts[w])
        return result

    degree=[]
    masks=[]
    for i in range(n):
        row=neighbors(i)
        degree.append(sum(weights[x] for x in row))
        if bits:
            mask=0
            for x in row:
                mask|=1<<(members[x][0]%bits)
            masks.append(mask)
            stats["mask_marks"]+=len(row)
    occupied=[m.bit_count() for m in masks]
    snap=None
    since=0
    for first in range(0,n,width):
        stop=min(first+width,n)
        left=[neighbors(i) for i in range(first,stop)]
        requests=defaultdict(int)
        for i,row in enumerate(left,first):
            for j in row:
                if i<j:
                    requests[j]|=1<<(i-first)
        for j,word in requests.items():
            right=left[j-first] if j<stop else None
            while word:
                bit=word&-word
                word-=bit
                i=first+bit.bit_length()-1
                if since>=interval:
                    snap=Snapshot(engine,stats)
                    since=0
                stats["candidates"]+=1
                denom=degree[i]*degree[j]
                if factors[i]<=factors[j] or factors[j]<=factors[i]:
                    common=min(degree[i],degree[j])
                    stats["containment"]+=1
                else:
                    bound=0
                    if snap is not None:
                        stats["lookups"]+=1
                        bound=snap.bound(i,j)
                    if bound:
                        stats["connected"]+=1
                    # floor(sqrt(bound * denom)), exactly, including ties
                    limit=isqrt((bound.numerator*denom)//bound.denominator)
                    reason=None
                    if min(degree[i],degree[j])<=limit:
                        reason="degree_skip"
                    elif bound and bits:
                        stats["mask_tests"]+=1
                        upper=(masks[i]&masks[j]).bit_count()+min(
                            degree[i]-occupied[i],degree[j]-occupied[j])
                        if upper<=limit:
                            reason="mask_skip"
                    if reason is None:
                        if right is None:
                            right=neighbors(j)
                            stats["right_builds"]+=1
                        a,b=left[i-first],right
                        da=degree[i]
                        if len(a)>len(b):
                            a,b=b,a
                            da=degree[j]
                        # A zero bottleneck can never eliminate an adjacent pair.
                        absent=0
                        for pos,x in enumerate(a,1):
                            stats["probes"]+=1
                            if x not in b:
                                absent+=weights[x]
                                if bound and da-absent<=limit:
                                    reason="partial_skip" if pos<len(a) else "final_skip"
                                    break
                        common=da-absent
                    if reason:
                        stats[reason]+=1
                        if audit:
                            real=sum(weights[x] for x in neighbors(j,True) if x in left[i-first])
                            assert Fraction(real*real,denom)<=bound
                        continue
                engine.add(i,j,Fraction(common*common,denom))
                since+=1
    top,forest,stats=engine.finish()
    stats["stored_edges"]=stats["protected"]+stats["forest"]
    return Certificate(maximum,members,list(posts.values()),top,forest).pack(),stats
