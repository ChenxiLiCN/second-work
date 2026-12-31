"""Schema-only admission for the A13 small-graph model.
The query callback supplies the original solver on the same immutable graph.
"""
from collections import Counter
from dataclasses import dataclass
from math import comb

from v3a13_certificate import Certificate,half_rows


def reach_pairs(rows):
    memberships=Counter(w for row in set(rows) for w in row)
    return sum(comb(n,2) for n in memberships.values())


@dataclass
class SchemaIndex:
    maximum: int
    tables: dict
    work: dict

    @classmethod
    def build(cls,graph,maximum,*,pair_limit=None):
        if maximum<2 or (pair_limit is not None and pair_limit<0):
            raise ValueError("invalid construction limit")
        sizes,relations=graph
        paths={}
        stats={}
        degree={}
        for a,b,edges in relations:
            if a==b or (a,b) in degree:
                raise ValueError("one cross-type relation per type pair required")
            unique=set(edges)
            degree[a,b]=Counter(x for x,_ in unique)
            degree[b,a]=Counter(y for _,y in unique)
        if len(sizes)>26:
            raise ValueError("local schema model uses A-Z")
        for a,b in sorted(degree):
            size=sum(degree[a,b].values())
            if not size:
                continue
            candidates=[(a,b,a)]
            # At most one non-return extension per directed relation. Select
            # maximum nonzero raw reach subject to the original incidence cap.
            best=None
            for x,c in degree:
                if x!=b or c==a:
                    continue
                raw=sum(xy*degree[b,c][y] for y,xy in degree[b,a].items())
                if 0<raw<=size and (best is None or (-raw,c)<best):
                    best=(-raw,c)
            if best is not None:
                c=best[1]
                candidates.append((a,b,c,b,a))
            for steps in candidates:
                path="-".join(chr(65+x) for x in steps)
                rows=half_rows(graph,path)
                incidences=sum(map(len,rows))
                assert incidences<=size
                cost=reach_pairs(rows)
                admitted=pair_limit is None or cost<=pair_limit
                stats[path]=dict(incidences=incidences,pair_bound=cost,admitted=admitted)
                if admitted:
                    index,counts=Certificate.build(rows,maximum,width=32)
                    assert counts["pairs"]<=cost
                    paths[path]=index.pack()
        return cls(maximum,paths,stats)

    def query(self,path,epsilon,mu,fallback):
        if path not in self.tables or mu>self.maximum:
            return fallback(path,epsilon,mu)
        return self.tables[path].query(epsilon,mu)
