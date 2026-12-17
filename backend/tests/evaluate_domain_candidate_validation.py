"""Validation-only candidate calibration; old/new holdout observations never enter fit."""
import json,math,hashlib,datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];B=ROOT/'output/marketplace-upgrade';D=B/'domain-optimization'
prototypes=json.loads((D/'prototypes-candidate.json').read_text())['prototypes']
rows=[r for r in json.loads((B/'image-domain/domain-observations.json').read_text()) if r['split']=='validation']
assert len(rows)==153 and all(r['split']=='validation' for r in rows)
def score(vector,label):return max(math.fsum(a*b for a,b in zip(vector,p['vector'])) for p in prototypes if p['domain']==label)
values=[{**{k:v for k,v in r.items() if k!='vector'},'new_positive':score(r['vector'],'IN_DOMAIN'),'new_negative':score(r['vector'],'OUT_OF_DOMAIN')} for r in rows]
def evaluate(policy):
 pos=[r for r in values if r['expected_domain']=='IN_DOMAIN'];neg=[r for r in values if r['expected_domain']=='OUT_OF_DOMAIN']
 accept=lambda r:r['new_positive']>=policy['minimum_positive_similarity'] and r['new_positive']-r['new_negative']>=policy['minimum_positive_gap']
 return {'flower_count':len(pos),'flower_accepted':sum(accept(r) for r in pos),'flower_false_rejection_rate':sum(not accept(r) for r in pos)/len(pos),'ood_count':len(neg),'ood_false_acceptances':sum(accept(r) for r in neg)}
choices=[]
# No similarity or margin threshold below the certified baseline; improvements
# must come from generic semantic coverage/negation correction, not broad relaxation.
for similarity in [.03,.05,.07,.09,.11]:
 for gap in [.005,.01,.015,.02,.025,.03]:
  policy={'minimum_positive_similarity':similarity,'minimum_positive_gap':gap,'minimum_negative_gap':.02};metrics=evaluate(policy)
  if metrics['ood_false_acceptances']==0:choices.append((metrics['flower_accepted'],-gap,-similarity,policy,metrics))
assert choices
_,_,_,policy,metrics=max(choices,key=lambda x:x[:3])
report={'status':'VALIDATION_ONLY_CANDIDATE_NOT_QUALIFIED','created':datetime.datetime.now(datetime.timezone.utc).isoformat(),'selection':'Only old validation153; new holdout and old holdout excluded. Fixed text concept candidate; no thresholds below baseline.','prototype_sha256':hashlib.sha256((D/'prototypes-candidate.json').read_bytes()).hexdigest(),'policy':policy,'validation':metrics,'observations':values}
(D/'validation-candidate.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps({'policy':policy,'validation':metrics}))
