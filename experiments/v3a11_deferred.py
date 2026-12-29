"""Bounded deferred votes on the original no_endpoint order, unit weights only."""
from v3a9_overlap import OverlapQuery


class Deferred(OverlapQuery):
    def __init__(self,*args,variant,**kwargs):
        super().__init__(*args,mode9="fixed",**kwargs)
        if variant not in ("noncore","all","lazy","pending"):
            raise ValueError(variant)
        self.variant_defer=variant
        self.hold=False
        self.deferred=[set() for _ in range(self.n)]
        self.release=None

    def activate(self,i):
        # The two lazy variants do not construct an active row for a hold.
        if not self.hold or self.variant_defer not in ("lazy","pending"):
            super().activate(i)

    def scan(self,i,j,p,t):
        # This entry is only used in qualification. The caller has already
        # performed all static and mask tests, including on a transferred pair.
        if self.hold:
            self.stats["predicate_qualify"]-=1
            self.stats["predicate_total"]-=1
            self.stats["queued"]+=1
            return None
        return super().scan(i,j,p,t)

    def _decide(self,i,j,phase):
        if self.release is not None:
            # Same active source and intact per-pair evidence. Do not charge
            # the earlier window/bitmap test twice.
            assert phase=="qualify" and not self.hold
            self.stats["predicate_qualify"]+=1
            self.stats["predicate_total"]+=1
            return super().scan(i,j,self.release,self._required(i,j))
        return super()._decide(i,j,phase)

    def _qualify(self):
        if self.mu>5:
            return super()._qualify()
        assert all(n==1 for n in self.weight)
        self.core=self._seed()
        self.saved=[[] for _ in range(self.k)]
        self.spilled,self.exhausted=set(),set()
        self.boundary=[-1]*self.k
        lower,upper=self.weight.copy(),self.degree.copy()
        decided=self.core|self._initial_noncore()

        def vote(i,j,yes):
            assert yes is not None
            if yes:
                self.saved[i].append(j)
                assert len(self.saved[i])<=self.capacity
            for x in (i,j):
                if x in decided:
                    continue
                if yes:
                    lower[x]+=1
                else:
                    upper[x]-=1
                if lower[x]>=self.mu:
                    self.core.add(x)
                    decided.add(x)
                elif upper[x]<self.mu:
                    decided.add(x)

        for i in range(self.k):
            if i in decided:
                continue
            pending=[]
            for j in self._stream(i):
                self.boundary[i]=j
                if j<i and self.boundary[j]>=i:
                    if i not in self.deferred[j]:
                        self.stats["incoming"]+=1
                        continue
                    self.deferred[j].remove(i)
                    self.stats["transferred"]+=1
                allowed=(self.variant_defer in ("all","lazy") or
                         (j not in self.core and (j in decided or self.variant_defer=="pending")))
                self.hold=allowed and lower[i]+len(pending)+1<self.mu
                yes=self._decide(i,j,"qualify")
                self.hold=False
                if yes is None:
                    pending.append((j,self.current))
                    assert lower[i]+len(pending)<self.mu
                else:
                    vote(i,j,yes)
                while pending and lower[i]+len(pending)>=self.mu and i not in decided:
                    other,self.release=pending.pop()
                    self.stats["released"]+=1
                    yes=self._decide(i,other,"qualify")
                    self.release=None
                    vote(i,other,yes)
                if i in decided:
                    break
            else:
                assert lower[i]+len(pending)<self.mu
                self.exhausted.add(i)
                decided.add(i)
            if pending:
                assert i not in self.core and len(pending)<=self.mu-2
                for j,_ in pending:
                    if j in decided and j not in self.core:
                        self.stats["discard_nn"]+=1
                    else:
                        self.deferred[i].add(j)
                        self.stats["retained"]+=1
        assert self.stats["queued"]==sum(self.stats[k] for k in ("released","discard_nn","retained"))

    def _memberships(self,labels):
        # A cut can hide a deferred edge, but its first owner is a noncore.
        # Restore such edges explicitly even for otherwise exhausted rows.
        groups=super()._memberships(labels)
        for i,targets in enumerate(self.deferred):
            for j in sorted(targets):
                assert i not in self.core
                if j not in self.core:
                    self.stats["late_nn"]+=1
                elif labels[j] in groups[i]:
                    self.stats["same_label"]+=1
                else:
                    self.stats["late_check"]+=1
                    if self._decide(i,j,"border"):
                        self.stats["late_yes"]+=1
                        groups[i].add(labels[j])
        s=self.stats
        assert s["retained"]==sum(s[k] for k in ("transferred","late_nn","same_label","late_check"))
        return groups
