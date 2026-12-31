"""A13 exact proof model. One structural certificate for all eps and 2 <= mu <= M.
No projected graph or sorted all-edge list is kept by the builder.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction


class Union:
    def __init__(self,n):
        self.parent=list(range(n))
        self.size=[1]*n

    def find(self,x):
        while x!=self.parent[x]:
            self.parent[x]=self.parent[self.parent[x]]
            x=self.parent[x]
        return x

    def merge(self,x,y):
        x,y=self.find(x),self.find(y)
        if x==y:
            return False
        if self.size[x]<self.size[y]:
            x,y=y,x
        self.parent[y]=x
        self.size[x]+=self.size[y]
        return True


def reduce_forest(n,edges):
    components=Union(n)
    return [(s,u,v) for s,u,v in sorted(edges,reverse=True) if components.merge(u,v)]


def half_rows(graph,path):
    # Local verifier: one relation per unordered pair of different types.
    sizes,relations=graph
    steps=[ord(x)-65 for x in path.split("-")]
    if len(steps)<3 or len(steps)%2==0 or steps!=steps[::-1]:
        raise ValueError("symmetric even-hop path required")
    adj={}
    for a,b,pairs in relations:
        if a==b or (a,b) in adj:
            raise ValueError("ambiguous relation")
        adj[a,b]=defaultdict(set)
        adj[b,a]=defaultdict(set)
        for x,y in pairs:
            adj[a,b][x].add(y)
            adj[b,a][y].add(x)
    half=steps[:len(steps)//2+1]
    rows=[]
    for x in range(sizes[steps[0]]):
        frontier={x}
        for a,b in zip(half,half[1:]):
            frontier={y for u in frontier for y in adj[a,b][u]}
        rows.append(frozenset(frontier))
    return rows


class Stream:
    """Input contract: each distinct, unordered adjacent class pair arrives once."""
    def __init__(self,weights,maximum,block=None):
        self.n=len(weights)
        self.weights=weights
        self.maximum=maximum
        self.block=max(1,self.n) if block is None else block
        if maximum<2 or self.block<1:
            raise ValueError("invalid threshold or batch size")
        self.top=[[] for _ in weights]
        self.forest=[]
        self.buffer=[]
        self.stats=Counter()

    def flush(self):
        if self.buffer:
            self.stats["batches"]+=1
            self.stats["sort_inputs"]+=len(self.forest)+len(self.buffer)
            self.forest=reduce_forest(self.n,self.forest+self.buffer)
            self.buffer.clear()

    def emit(self,s,i,j):
        self.buffer.append((s,min(i,j),max(i,j)))
        self.stats["residual"]+=1
        if len(self.buffer)>=self.block:
            self.flush()

    def offer(self,i,j,s):
        if self.weights[i]>=self.maximum:
            return False
        row=self.top[i]
        row.append((s,j))
        row.sort(reverse=True)
        votes=self.weights[i]
        end=0
        while end<len(row) and votes<self.maximum:
            votes+=self.weights[row[end][1]]
            end+=1
        removed=row[end:]
        del row[end:]
        retained=True
        for score,v in removed:
            if v==j:
                retained=False
            else:
                self.stats["evicted"]+=1
                # Once the other endpoint also drops the edge it can never return.
                if not any(x==i for _,x in self.top[v]):
                    self.emit(score,i,v)
        return retained

    def add(self,i,j,s):
        self.stats["pairs"]+=1
        # Both endpoints must process the edge, even if the first keeps it.
        a=self.offer(i,j,s)
        b=self.offer(j,i,s)
        if not (a or b):
            self.emit(s,i,j)

    def finish(self):
        self.flush()
        if any(len(r)>max(0,self.maximum-self.weights[i]) for i,r in enumerate(self.top)):
            raise AssertionError("top capacity")
        self.stats["slots"]=sum(map(len,self.top))
        self.stats["forest"]=len(self.forest)
        self.stats["protected"]=sum(1 for i,r in enumerate(self.top) for _,j in r
                                    if i<j or not any(v==i for _,v in self.top[j]))
        if self.stats["pairs"]!=self.stats["protected"]+self.stats["residual"]:
            raise AssertionError("lost/duplicated edge")
        return self.top,self.forest,self.stats


@dataclass
class Certificate:
    maximum: int
    members: list
    postings: list
    top: list
    forest: list

    @classmethod
    def build(cls,rows,maximum,block=None,compress=True,width=1):
        if not 1<=width<=64:
            raise ValueError("source block width must be 1..64")
        ids={}
        members=[]
        factors=[]
        for u,raw in enumerate(rows):
            signature=frozenset(raw)
            if signature and compress and signature in ids:
                members[ids[signature]].append(u)
            else:
                if signature and compress:
                    ids[signature]=len(members)
                members.append([u])
                factors.append(signature)
        weights=list(map(len,members))
        n=len(weights)
        by_center=defaultdict(list)
        for i,row in enumerate(factors):
            for w in row:
                by_center[w].append(i)
        engine=Stream(weights,maximum,block)
        stats=engine.stats
        stats.update(vertices=len(rows),classes=n,incidences=sum(map(len,factors)),
                     original_incidences=sum(map(len,rows)))
        def neighborhood(i):
            seen={i}
            for w in factors[i]:
                stats["posting_reads"]+=len(by_center[w])
                seen.update(by_center[w])
            return seen
        # Degree preparation uses a single scratch row. It can instead use
        # compatible round-trip metadata if already available.
        degree=[sum(weights[x] for x in neighborhood(i)) for i in range(n)]
        stats["degree_reads"]=stats["posting_reads"]
        stats["original_edges"]=sum(weights[i]*(d-1) for i,d in enumerate(degree))//2
        # One bit per source in the current block. Gather outgoing
        # adjacencies once, expand a non-local right row at most once per block.
        width=min(width,max(1,n//2))
        for first in range(0,n,width):
            stop=min(n,first+width)
            left=[neighborhood(i) for i in range(first,stop)]
            requested=defaultdict(int)
            for i,row in enumerate(left,first):
                for j in row:
                    if j>i:
                        requested[j]|=1<<(i-first)
            for j,word in requested.items():
                right=left[j-first] if j<stop else None
                while word:
                    low=word&-word
                    word-=low
                    i=first+low.bit_length()-1
                    if factors[i]<=factors[j] or factors[j]<=factors[i]:
                        common=min(degree[i],degree[j])
                        stats["containment"]+=1
                    else:
                        if right is None:
                            right=neighborhood(j)
                            stats["right_builds"]+=1
                        a,b=left[i-first],right
                        if len(a)>len(b):
                            a,b=b,a
                        stats["membership_probes"]+=len(a)
                        common=sum(weights[x] for x in a if x in b)
                    engine.add(i,j,Fraction(common*common,degree[i]*degree[j]))
            del left,requested
        top,forest,stats=engine.finish()
        return cls(maximum,members,list(by_center.values()),top,forest),stats

    def pack(self):
        # Once the sparsifier is complete, endpoint ownership is immaterial.
        # New arrays contain no references to the streaming engine.
        edges=[(s,min(i,j),max(i,j)) for i,row in enumerate(self.top)
               for s,j in row if i<j or not any(x==i for _,x in self.top[j])]
        edges.extend(self.forest)
        return Sparse(self.maximum,self.members,self.postings,edges)

    def query(self,epsilon,mu):
        eps=Fraction(epsilon)
        if not (0<eps<=1 and 2<=mu<=self.maximum):
            raise ValueError("outside certificate range")
        cutoff=eps*eps
        n=len(self.members)
        core=[len(group)+sum(len(self.members[j]) for s,j in self.top[i] if s>=cutoff)>=mu
              for i,group in enumerate(self.members)]
        sets=Union(n)
        for i,row in enumerate(self.top):
            if core[i]:
                for s,j in row:
                    if s>=cutoff and core[j]:
                        sets.merge(i,j)
        for s,i,j in self.forest:
            if s>=cutoff:
                if not core[i] or not core[j]:
                    raise AssertionError("unsafe residual edge")
                sets.merge(i,j)
        return render(self.members,self.postings,core,sets,self.top,cutoff)


@dataclass
class Sparse:
    maximum: int
    members: list
    postings: list
    edges: list

    def query(self,epsilon,mu):
        eps=Fraction(epsilon)
        if not (0<eps<=1 and 2<=mu<=self.maximum):
            raise ValueError("outside certificate range")
        cutoff=eps*eps
        n=len(self.members)
        count=list(map(len,self.members))
        for s,i,j in self.edges:
            if s>=cutoff:
                count[i]+=len(self.members[j])
                count[j]+=len(self.members[i])
        core=[c>=mu for c in count]
        sets=Union(n)
        for s,i,j in self.edges:
            if s>=cutoff and core[i] and core[j]:
                sets.merge(i,j)
        borders=[[] for _ in range(n)]
        for s,i,j in self.edges:
            if s>=cutoff and core[i]!=core[j]:
                if core[i]:
                    i,j=j,i
                borders[i].append((s,j))
        return render(self.members,self.postings,core,sets,borders,cutoff)


def render(members,postings,core,sets,top,cutoff):
    n=len(members)
    minimum={}
    for i,group in enumerate(members):
        if core[i]:
            minimum.setdefault(sets.find(i),group[0])
    labels=[set() for _ in range(n)]
    for i in range(n):
        if core[i]:
            labels[i].add(minimum[sets.find(i)])
        else:
            for s,j in top[i]:
                if s>=cutoff and core[j]:
                    labels[i].add(minimum[sets.find(j)])
    touched=[set() for _ in range(n)]
    if any(not item for item in labels):
        for posting in postings:
            two=set()
            for i in posting:
                for c in labels[i]:
                    two.add(c)
                    if len(two)==2:
                        break
                if len(two)==2:
                    break
            for i in posting:
                if not labels[i] and len(touched[i])<2:
                    touched[i].update(two)
    size=sum(map(len,members))
    result=dict(cores=[False]*size,roles=[None]*size,memberships=[None]*size)
    for i,group in enumerate(members):
        role="core" if core[i] else "border" if labels[i] else (
             "hub" if len(touched[i])>=2 else "outlier")
        out=sorted(labels[i])
        for vertex in group:
            result["cores"][vertex]=core[i]
            result["roles"][vertex]=role
            result["memberships"][vertex]=list(out)
    return result
