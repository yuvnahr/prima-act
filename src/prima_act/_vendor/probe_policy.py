"""Candidate-adaptive tail probing; historical PrefixRisk remains unchanged."""
from collections import Counter
import math
from numbers import Integral
import re
from time import perf_counter,process_time


def words(text): return re.findall(r'\w+',text.casefold())


def identities(ids):
    if len(ids)!=100 or len(set(ids))!=100 or any(isinstance(i,bool) or not isinstance(i,Integral) or i<0 for i in ids):
        raise ValueError('100 unique nonnegative corpus row IDs required')


class BM25Index:
    """Fixed public-corpus preparation, with no query labels or neural logits."""
    def __init__(self,docs):
        start,cpu=perf_counter(),process_time()
        self.counts=[]; self.lengths=[]; frequency=Counter()
        for doc in docs:
            tokens=words(doc['text']); counts=Counter(tokens)
            self.counts.append(counts); self.lengths.append(len(tokens)); frequency.update(counts.keys())
        if not self.counts: raise ValueError('empty corpus')
        self.idf={w:math.log1p((len(docs)-n+.5)/(n+.5)) for w,n in frequency.items()}
        self.prepare_wall_seconds=perf_counter()-start; self.prepare_cpu_seconds=process_time()-cpu

    def select(self,query,ids,k):
        identities(ids)
        if not isinstance(k,Integral) or isinstance(k,bool) or not 0<=k<=36: raise ValueError('invalid tail budget')
        if any(i>=len(self.counts) for i in ids): raise ValueError('corpus row out of range')
        terms=sorted(set(words(query))); scores=[]
        for position in range(64,100):
            i=ids[position]; count=self.counts[i]; norm=1.2*(.25+.75*self.lengths[i]/150)
            score=sum(self.idf.get(w,0.)*count[w]*2.2/(count[w]+norm) for w in terms if w in count)
            scores.append((score,position))
        # Query-IDF normalization is constant across candidates; canonical term
        # order makes the numeric tie behavior reproducible across hash seeds.
        return tuple(p for _,p in sorted(scores,key=lambda v:(-v[0],v[1]))[:k])


def run(ids,tail_positions,max_pairs,scorer,charge):
    """Charge before each call; callback failures propagate after the charge.

    scorer receives original acquisition positions, not document IDs. Successful
    scores are reused once. A budget-truncated result has no harm certificate.
    """
    identities(ids)
    if isinstance(max_pairs,bool) or not isinstance(max_pairs,Integral) or not 0<=max_pairs<=100:
        raise ValueError('pair budget outside [0,100]')
    tail=tuple(tail_positions)
    if len(set(tail))!=len(tail) or any(isinstance(p,bool) or not isinstance(p,Integral) or not 64<=p<100 for p in tail):
        raise ValueError('invalid or repeated tail position')
    positions=tuple(range(64))+tail; paid=[]; logits=[]
    for begin in range(0,len(positions),32):
        batch=positions[begin:begin+32]
        if len(paid)+len(batch)>max_pairs: break
        charge(batch)
        values=list(scorer(batch))
        if len(values)!=len(batch) or not all(math.isfinite(v) for v in values): raise ValueError('invalid scorer output')
        paid.extend(batch); logits.extend(values)
    ranking=sorted(range(len(paid)),key=lambda j:(-logits[j],ids[paid[j]]))[:10]
    return dict(paid_positions=paid,raw_logits=logits,ids=[ids[paid[j]] for j in ranking],
                pairs=len(paid),target_pairs=len(positions),incomplete=len(paid)!=len(positions))
