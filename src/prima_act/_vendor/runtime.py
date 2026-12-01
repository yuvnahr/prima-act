"""Deployable methods only. Receives source records and query; no annotation imports."""
import hashlib
import math
from functools import partial
from .selector import Source,Atom,atomize,graph_for,closure,words,prompt,validate_sources
METHODS=('sentence','window','closure','coalesced')
CAPS=(192,256,384)
PACKING_MODES=('per_atom','coalesced','shared_metadata','hybrid')
COALESCED_PACKINGS=('coalesced','hybrid')

def validate_atoms(sources, atoms, *, ordered=True):
 """Built-in format contract; custom packers need not use this contract."""
 validate_sources(sources)
 previous = None
 for k, a in enumerate(atoms):
  if type(a.key) is not int or a.key != k:
   raise ValueError('atom keys must equal their list indices')
  if any(type(x) is not int for x in (a.source, a.start, a.end)):
   raise ValueError('atom coordinates must be integers')
  if not 0 <= a.source < len(sources) or not 0 <= a.start < a.end <= len(sources[a.source].text):
   raise ValueError('invalid atom span')
  if ordered and previous is not None:
   if a.source < previous.source or (a.source == previous.source and a.start < previous.end):
    raise ValueError('atoms must be source ordered and nonoverlapping')
  previous = a

def pack(sources,atoms,selected,coalesce=False,*,packing=None):
 """Return canonical provenance records for the requested packing mode."""
 validate_atoms(sources, atoms)
 return _pack_validated(sources, atoms, selected, coalesce, packing=packing)


def prepare_packer(sources, atoms):
 """Validate a fixed collection once for repeated calls to the built-in packer."""
 sources, atoms = tuple(sources), tuple(atoms)
 validate_atoms(sources, atoms)
 digests = {i: hashlib.sha256(s.text.encode('utf8')).hexdigest() for i, s in enumerate(sources)}
 return partial(_pack_validated, sources, atoms, digests=digests)


def _pack_validated(sources,atoms,selected,coalesce=False,*,digests=None,packing=None):
 if packing is not None:
  if packing not in PACKING_MODES:
   raise ValueError('unknown packing')
  coalesce = packing in COALESCED_PACKINGS
 selected = set(selected)
 if any(type(k) is not int or not 0 <= k < len(atoms) for k in selected):
  raise ValueError('unknown selected atom')
 groups=[]
 for k in sorted(selected):
  a=atoms[k]
  if coalesce and groups and groups[-1][-1].source==a.source and groups[-1][-1].key+1==k and all(c.isspace() for c in sources[a.source].text[groups[-1][-1].end:a.start]):groups[-1].append(a)
  else:groups.append([a])
 if digests is None:
  digests={i:hashlib.sha256(s.text.encode('utf8')).hexdigest() for i,s in enumerate(sources)}
 return [dict(label=f'E{g[0].key+1}',source_id=sources[g[0].source].source_id,version=sources[g[0].source].version,sha256=digests[g[0].source],start=g[0].start,end=g[-1].end,text=sources[g[0].source].text[g[0].start:g[-1].end]) for g in groups]

def verify(records,sources):
 lookup={(s.source_id,s.version):s for s in sources}
 for rec in records:
  s=lookup[(rec['source_id'],rec['version'])]
  if rec['sha256']!=hashlib.sha256(s.text.encode('utf8')).hexdigest():raise ValueError('digest mismatch')
  a,b=rec['start'],rec['end']
  if type(a)!=int or type(b)!=int or not 0<=a<b<=len(s.text):raise ValueError('invalid span')
  if s.text[a:b]!=rec['text']:raise ValueError('span mismatch')
 return True

def cross_encoder_logits(cross_encoder, pairs):
 logits=[float(score) for score in cross_encoder(pairs)]
 if len(logits)!=len(pairs) or not all(math.isfinite(score) for score in logits):
  raise ValueError('cross-encoder must return one finite logit per atom')
 return logits


def softmax(logits):
 peak=max(logits)
 weights=[math.exp(score-peak) for score in logits]
 total=math.fsum(weights)
 return [weight / total for weight in weights]


def utility_scores(query, sources, atoms, *, cross_encoder=None, logits=None):
 """Return lexical utility, or hybrid utility in integer thousandths for ILP."""
 texts=[sources[a.source].text[a.start:a.end] for a in atoms]
 qwords=words(query)
 lexical=[len(qwords & words(t)) for t in texts]
 if (cross_encoder is None and logits is None) or not texts:
  return lexical
 if logits is None:
  logits=cross_encoder_logits(cross_encoder, [(query,t) for t in texts])
 # 0.8 * softmax(logits) * 100 + 0.2 * lexical overlap, in thousandths.
 return [round(80_000 * weight + 200 * overlap)
         for weight,overlap in zip(softmax(logits),lexical)]


def prepare(case, *, cross_encoder=None):
 sources=[Source(**s) for s in case['sources']];validate_sources(sources);atoms=atomize(sources)
 graph=graph_for(sources,atoms)
 utility=utility_scores(case['query'],sources,atoms,cross_encoder=cross_encoder)
 return sources,atoms,graph,utility

def greedy(query,sources,atoms,graph,utility,budget,count,method):
 # Same marginal utility-gain / exact-token-delta ranking as Session 1.
 coalesce=method=='coalesced';selected=set();calls=0
 def materialize(keys):return pack(sources,atoms,keys,coalesce)
 def cost(keys):
  nonlocal calls
  calls+=1;return count(prompt(query,materialize(keys)))
 floor=cost(set())
 if floor>budget:return dict(prompt=None,records=[],selected=[],tokens=0,status='base_prompt_overflow',count_calls=calls)
 current=floor
 while True:
  options=[]
  for a in atoms:
   if a.key in selected:continue
   add={a.key}
   if method in ('closure','coalesced'):add=closure(add,graph)
   elif method=='window':add.update(b.key for b in atoms if b.source==a.source and abs(b.key-a.key)<=1)
   candidate=selected|add;c=cost(candidate)
   if c<=budget:
    gain=sum(utility[k] for k in add-selected)
    options.append((gain/max(1,c-current),gain,-a.key,candidate,c))
  if not options:break
  choice=max(options,key=lambda o:o[:3])
  if choice[1]<=0:break
  selected,current=choice[3:]
 records=materialize(selected);p=prompt(query,records);actual=count(p)
 assert actual<=budget;verify(records,sources)
 if method in ('closure','coalesced'):assert closure(selected,graph)==selected
 return dict(prompt=p,records=records,selected=sorted(selected),tokens=actual,status='selected_unverified' if selected else 'no_support_fits',count_calls=calls)

def compress(case,budget,count,method,*,cross_encoder=None):
 if method not in METHODS+('uncompressed',):raise ValueError('unknown method')
 sources,atoms,graph,utility=prepare(case,cross_encoder=None if method=='uncompressed' else cross_encoder)
 if method=='uncompressed':
  records=pack(sources,atoms,range(len(atoms)),True);p=prompt(case['query'],records)
  return dict(prompt=p,records=records,selected=list(range(len(atoms))),tokens=count(p),status='uncompressed',count_calls=1)
 return greedy(case['query'],sources,atoms,graph,utility,budget,count,method)
