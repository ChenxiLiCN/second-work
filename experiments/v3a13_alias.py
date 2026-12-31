"""A13: certify a terminal two-hop reduction without materializing a projection."""
from collections import Counter,defaultdict
from dataclasses import dataclass

from v3a13_schema import SchemaIndex


def dominated(upstream,successors,stats,remaining=None):
    """Test R S S^T R^T == R R^T by containment, including the diagonal.
    upstream[y] = R^T[y], successors[y] = S[y]. False is inconclusive.
    """
    def charge(count):
        if remaining is not None:
            if remaining[0]<count:
                stats["budget_stops"]+=1
                return False
            remaining[0]-=count
        stats["work"]+=count
        return True

    leaders={}
    # If an occupied column is lost, even a diagonal-only difference can
    # become an edge when another relation is prepended.
    for y,parents in upstream.items():
        if not charge(1):
            return False
        if not parents:
            continue
        out=successors.get(y,())
        if not out:
            stats["dead_column"]+=1
            return False
        for z in out:
            if not charge(1):
                return False
            best=leaders.get(z)
            if best is None or len(parents)>len(upstream[best]):
                leaders[z]=y
    for y,parents in upstream.items():
        if not parents:
            continue
        for z in successors[y]:
            if not charge(1):
                return False
            if y!=leaders[z]:
                if not charge(len(parents)):
                    return False
                if not parents<=upstream[leaders[z]]:
                    stats["incomparable"]+=1
                    return False
    return True


def verify_rows(forward,upstream,successors,back,stats,remaining=None):
    """Exact comparison of Boolean-relation rows, without adding a self bit.
    Returns False on either a mismatch or budget exhaustion.
    """
    def pay(n):
        if remaining is not None:
            if remaining[0]<n:
                stats["budget_stops"]+=1
                return False
            remaining[0]-=n
        stats["work"]+=n
        stats["row_work"]+=n
        return True

    for ys in forward.values():
        if not pay(len(ys)):
            return False
        short=set()
        zs=set()
        for y in ys:
            nxt=successors.get(y,())
            if not pay(len(upstream[y])+len(nxt)):
                return False
            short.update(upstream[y])
            zs.update(nxt)
        middle=set()
        for z in zs:
            if not pay(len(back[z])):
                return False
            middle.update(back[z])
        long=set()
        for y in middle:
            parents=upstream.get(y,())
            if not pay(len(parents)):
                return False
            long.update(parents)
        if not pay(len(short)) or short!=long:
            return False
    return True


def transitions(graph,limit=None,exact=False):
    if limit is not None and limit<0:
        raise ValueError("negative reduction budget")
    remaining=None if limit is None else [limit]
    adj={}
    stats=Counter()
    for a,b,edges in graph[1]:
        if a==b or (a,b) in adj:
            raise ValueError("expected a unique cross-type relation")
        adj[a,b]=defaultdict(set)
        adj[b,a]=defaultdict(set)
        for x,y in edges:
            adj[a,b][x].add(y)
            adj[b,a][y].add(x)
    good=set()
    for x,y in sorted(adj):
        for a,z in sorted(adj):
            if a!=y:
                continue
            if remaining is not None and remaining[0]==0:
                return good,stats
            stats["tests"]+=1
            if dominated(adj[y,x],adj[y,z],stats,remaining):
                good.add((x,y,z))
                stats["certified"]+=1
            elif exact and verify_rows(adj[x,y],adj[y,x],adj[y,z],adj[z,y],stats,remaining):
                good.add((x,y,z))
                stats["additional"]+=1
    return good,stats


@dataclass
class AliasIndex:
    base: SchemaIndex
    good: set
    stats: Counter

    @classmethod
    def build(cls,graph,maximum,*,pair_limit=None,reduction_limit=None,exact=False):
        # Reuse the entire A13 baseline for a matched comparison. Avoid extra
        # table construction for aliases. Skipping existing duplicate builds
        # is a separate optimization, not counted by this model.
        base=SchemaIndex.build(graph,maximum,pair_limit=pair_limit)
        good,stats=transitions(graph,reduction_limit,exact)
        return cls(base,good,stats)

    def route(self,path,mu):
        if mu>self.base.maximum:
            return None
        types=path.split("-")
        if len(types)<3 or len(types)%2==0 or types!=types[::-1]:
            raise ValueError("symmetric even-hop path required")
        if path in self.base.tables:
            return path
        half=[ord(x)-65 for x in types[:len(types)//2+1]]
        while len(half)>2 and tuple(half[-3:]) in self.good:
            half.pop()
            if len(half)<=3:  # SchemaIndex stores only two- and four-hop paths.
                short="-".join(chr(65+i) for i in half+half[-2::-1])
                if short in self.base.tables:
                    return short
        return None

    def query(self,path,epsilon,mu,fallback):
        key=self.route(path,mu)
        if key is None:
            return fallback(path,epsilon,mu)
        return self.base.tables[key].query(epsilon,mu)
