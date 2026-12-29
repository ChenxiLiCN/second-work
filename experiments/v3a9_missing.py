"""Exact streaming alternatives for a qualified pair with complete posting counts.
postings[w] is in original ID order, witnesses[x] in increasing witness ID order.
IDs inside the Python model can be ranks. Only reverse lists are binary searched.
"""
from typing import NamedTuple


class Result(NamedTuple):
    similar: bool
    lower: int
    upper: int
    reads: int
    checks: int
    active_tests: int
    marks: int
    probes: int=0
    comparisons: int=0
    skipped_zero: int=0
    skipped_tail: int=0
    anchor_length: int=0


def ordinary(postings,ws,j,active,degree,t,step):
    seen={j}
    found=1
    reads=checks=0
    for w in ws:
        for x in postings[w]:
            reads+=1
            if x not in seen:
                seen.add(x)
                found+=x in active
            if reads%step==0:
                checks+=1
                upper=found+degree-len(seen)
                if found>=t or upper<t:
                    return Result(found>=t,found,upper,reads,checks,len(seen),reads+1)
    if len(seen)!=degree:
        raise AssertionError("wrong degree")
    return Result(found>=t,found,found,reads,checks,len(seen),reads+1)


def member(row,w):
    """Return membership and number of reverse-list positions inspected."""
    lo,hi,n=0,len(row),0
    while lo<hi:
        mid=(lo+hi)//2
        n+=1
        if row[mid]==w:
            return True,n
        if row[mid]<w:
            lo=mid+1
        else:
            hi=mid
    return False,n


def missing(postings,witnesses,counts,active,degree,t,step=64,anchor=None):
    """counts maps every right witness to its *exact* number outside active.
    The optional anchor is one witness with a positive count.
    step=0 checks the predicate only on missing occurrences, after initialization.
    """
    seen=set()
    distinct=counts[anchor] if anchor is not None else 0
    left=sum(counts.values())-distinct
    reads=checks=marks=probes=comparisons=zero=tail=0
    anchor_length=len(postings[anchor]) if anchor is not None else 0

    def finish():
        # Missing union size is in [distinct, distinct + left].
        return Result(degree-distinct-left>=t,max(0,degree-distinct-left),
                      degree-distinct,reads,checks,reads,marks,probes,comparisons,
                      zero,tail,anchor_length)

    checks+=1
    if degree-distinct-left>=t or degree-distinct<t:
        return finish()
    for w,need in counts.items():
        if w==anchor:
            continue
        row=postings[w]
        if not need:
            zero+=len(row)
            continue
        for pos,x in enumerate(row):
            reads+=1
            outside=x not in active
            if outside:
                need-=1
                left-=1
                marks+=1
                if x not in seen:
                    seen.add(x)
                    covered=False
                    if anchor is not None:
                        covered,cost=member(witnesses[x],anchor)
                        probes+=1
                        comparisons+=cost
                    distinct+=not covered
            if (outside if not step else reads%step==0) or not left:
                checks+=1
                if degree-distinct-left>=t or degree-distinct<t:
                    return finish()
            if not need:
                tail+=len(row)-pos-1
                break
        if need:
            raise AssertionError("posting contains fewer missing IDs than promised")
    raise AssertionError("remaining count not exhausted")


def safe_to_skip(postings,counts,t):
    """Can miss-only streaming ever read more than the original 64-item loop?
    Return True only when premature acceptance by the original is impossible.
    Requires unchanged physical order and the original right endpoint in every row.
    """
    length=sum(len(postings[w]) for w,n in counts.items() if n)
    if length<=64:
        return True
    # Last possible baseline block boundary strictly before length.
    budget=((length-1)//64)*64
    hits=1
    for w,n in counts.items():
        size=len(postings[w])
        hits+=min(size-1-n,budget)
        if hits>=t:
            return False
        budget-=min(budget,size)
        if not budget:
            break
    return True


def completed_counts(ws,postings,progress):
    counts={}
    for w in ws:
        offset,hits,misses=progress[w]
        if offset!=len(postings[w]) or offset!=hits+misses or min(hits,misses)<0:
            raise ValueError("complete witness counts required")
        counts[w]=misses
    return counts
