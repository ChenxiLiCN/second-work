"""A14 threshold extension for COMPLETE A13 top-list + residual-forest certificates.
Local proof model only. Not valid for arbitrary sparsifiers or early-cut builds.
"""
from collections import Counter
from fractions import Fraction
from v3a13_certificate import Certificate,Stream,Union,render


def shrink(cert,maximum):
    """Replay only saved scores, keeping the original class IDs and tie order.

    Requires a complete packed A13 certificate. Membership and posting tables
    are shared read-only. The caller keeps the original closed degrees.
    """
    if type(maximum) is not int or not 2<=maximum<=cert.maximum:
        raise ValueError("target capacity must be between 2 and source capacity")
    engine=Stream(list(map(len,cert.members)),maximum)
    for score,i,j in cert.edges:
        engine.add(i,j,score)
    top,forest,_=engine.finish()
    return Certificate(maximum,cert.members,cert.postings,top,forest).pack()


def query(cert,degree,epsilon,mu,*,stats=None):
    """Inputs are restricted to the same fields stored by the A13 binary format."""
    if type(mu) is not int or mu<2:
        raise ValueError("mu must be an integer >= 2")
    eps=Fraction(epsilon)
    if not 0<eps<=1:
        raise ValueError("invalid epsilon")
    s=stats if stats is not None else Counter()
    m=cert.maximum
    limit=eps*eps
    weights=list(map(len,cert.members))
    g=len(weights)
    if len(degree)!=g:
        raise ValueError("degree vector has wrong length")
    # No changes to the stored format or to the standard A13 query interface.
    if mu<=m+1:
        s["direct"]+=1
        return type(cert)(m+1,cert.members,cert.postings,cert.edges).query(epsilon,mu)

    votes=weights[:]
    covered=weights[:]
    retained=[set() for _ in weights]
    active=[]
    for score,i,j in cert.edges:
        covered[i]+=weights[j]
        covered[j]+=weights[i]
        retained[i].add(j)
        retained[j].add(i)
        if score>=limit:
            votes[i]+=weights[j]
            votes[j]+=weights[i]
            active.append((score,i,j))
    assert all(v<=a<=d for v,a,d in zip(votes,covered,degree))
    strong=[v>=m+2 for v in votes]
    comps=Union(g)
    for _,i,j in active:
        if strong[i] and strong[j]:
            comps.merge(i,j)
    # Every omitted active edge has a nonempty path interior in one strong
    # component. Endpoints sit inside it or are adjacent to it by an active edge.
    touch=[set() for _ in weights]
    for i in range(g):
        if strong[i]:
            touch[i].add(comps.find(i))
    for _,i,j in active:
        if strong[i] and votes[j]==m+1:
            touch[j].add(comps.find(i))
        if strong[j] and votes[i]==m+1:
            touch[i].add(comps.find(j))
    risky={i for i in range(g) if touch[i] and degree[i]>covered[i]}
    weak={i for i in risky if not strong[i]}
    maybe={i for i in risky if votes[i]<mu<=votes[i]+degree[i]-covered[i]}
    s["risk"]+=len(risky)
    s["weak"]+=len(weak)
    s["maybe"]+=len(maybe)

    # Build reverse access only if an omitted edge might matter. Singleton
    # postings were discarded during persistence and cannot add another class.
    inverse=None
    def row(i):
        nonlocal inverse
        if inverse is None:
            inverse=[[] for _ in weights]
            for k,p in enumerate(cert.postings):
                for v in p:
                    inverse[v].append(k)
                    s["inverse_items"]+=1
        seen={i}
        s["expanded"]+=1
        for k in inverse[i]:
            p=cert.postings[k]
            seen.update(p)
            s["posting_reads"]+=len(p)
        return seen

    def visit(owners,phase):
        for i in sorted(owners):
            if phase==1 and votes[i]>=mu:
                continue
            a=row(i)
            for j in sorted(a):
                if phase==1 and votes[i]>=mu:
                    break
                if (j==i or j not in risky or j in retained[i] or
                        (j in owners and j<i) or touch[i].isdisjoint(touch[j])):
                    continue
                if phase==2 and ((not core[i] and not core[j]) or
                         (core[i] and core[j] and groups.find(i)==groups.find(j))):
                    continue
                if min(degree[i],degree[j])*limit.denominator < max(degree[i],degree[j])*limit.numerator:
                    continue
                s["vote_pairs" if phase==1 else "output_pairs"]+=1
                b=row(j)
                common=sum(weights[x] for x in a&b)
                if common*common*limit.denominator>=degree[i]*degree[j]*limit.numerator:
                    yield i,j

    # Endpoints are counted independently; the same pair can be checked twice.
    if maybe:
        for i in sorted(maybe):
            if votes[i]>=mu:
                continue
            # The order in a row is immaterial. A positive test contributes
            # to the current endpoint only, so no cross-row dedup is required.
            for _,j in visit({i},1):
                s["positive_votes"]+=1
                votes[i]+=weights[j]
    core=[v>=mu for v in votes]
    groups=Union(g)
    borders=[[] for _ in weights]

    def apply(i,j):
        if core[i] and core[j]:
            groups.merge(i,j)
        elif core[i]!=core[j]:
            if core[i]:
                i,j=j,i
            borders[i].append((limit,j))

    for _,i,j in active:
        apply(i,j)
    if mu>m+2:
        # No need to revisit edges internal to an already certified core
        # component. If a strong component contains a noncore it may split.
        fragile={comps.find(i) for i in range(g) if strong[i] and not core[i]}
        owners=weak|{i for i in risky if strong[i] and comps.find(i) in fragile}
        if any(core):
            for i,j in visit(owners,2):
                s["positive_output"]+=1
                apply(i,j)
    if inverse is None:
        s["no_expansion"]+=1
    return render(cert.members,cert.postings,core,groups,borders,limit)
