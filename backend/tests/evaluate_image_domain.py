"""Offline validation-only fit, frozen holdout reporting. No DB/provider calls."""
from pathlib import Path
from hashlib import sha256
import json,sys,time

import numpy as np
import onnxruntime as ort
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'backend'))
from app.services.image_domain_service import domain_scores,decision_from_scores,prototypes
from app.services.image_search_service import prepare_model_image
MANIFEST=Path(sys.argv[1]);OUT=MANIFEST.parent
MODEL=Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/siglip2-model/vision_model_q4.onnx')
assert sha256(MODEL.read_bytes()).hexdigest()=='03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa'
manifest=json.loads(MANIFEST.read_text(encoding='utf-8-sig'));rows=manifest.get('rows',manifest.get('cases',[])) if isinstance(manifest,dict) else manifest
assert rows and all(r['split'] in ('validation','holdout') for r in rows)
groups={s:{r['source_group'] for r in rows if r['split']==s} for s in ('validation','holdout')};assert not groups['validation']&groups['holdout']
leakage={s:{r['leakage_group'] for r in rows if r['split']==s} for s in ('validation','holdout')};assert not leakage['validation']&leakage['holdout']
opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
start=time.perf_counter();session=ort.InferenceSession(str(MODEL),sess_options=opts,providers=['CPUExecutionProvider']);init_ms=(time.perf_counter()-start)*1000

def embed(image):
 source=np.asarray(ImageOps.exif_transpose(image).convert('RGBA'),dtype=np.float32)
 source=source[:,:,:3]*(source[:,:,3:4]/255)+255-source[:,:,3:4]
 h,w=source.shape[:2];xs=np.clip((np.arange(224)+.5)*w/224-.5,0,w-1);ys=np.clip((np.arange(224)+.5)*h/224-.5,0,h-1)
 x0=xs.astype(int);x1=np.minimum(x0+1,w-1);dx=(xs-x0)[None,:,None];y0=ys.astype(int);y1=np.minimum(y0+1,h-1);dy=(ys-y0)[:,None,None]
 top=source[y0[:,None],x0[None,:]]*(1-dx)+source[y0[:,None],x1[None,:]]*dx
 bottom=source[y1[:,None],x0[None,:]]*(1-dx)+source[y1[:,None],x1[None,:]]*dx
 pixels=((top*(1-dy)+bottom*dy)/127.5-1).astype(np.float32).transpose(2,0,1)[None,...]
 vector=session.run(['pooler_output'],{'pixel_values':pixels})[0].reshape(-1);return (vector/np.linalg.norm(vector)).tolist()
observations=[]
for r in rows:
 path=Path(r['path']);path=path if path.is_absolute() else OUT/path
 raw=path.read_bytes();assert sha256(raw).hexdigest()==r['sha256']
 started=time.perf_counter()
 with Image.open(path) as image:vector=embed(image)
 positive,negative=domain_scores(vector)
 observations.append(dict(id=r['id'],source_group=r['source_group'],split=r['split'],expected_domain=r['expected_domain'],category=r['category'],positive=positive,negative=negative,latency_ms=(time.perf_counter()-started)*1000,sha256=r['sha256'],vector=vector))
 print(json.dumps(dict(done=len(observations),total=len(rows))),flush=True) if len(observations)%25==0 else None
(OUT/'domain-observations.json').write_text(json.dumps(observations),encoding='utf8')
validation=[r for r in observations if r['split']=='validation'];holdout=[r for r in observations if r['split']=='holdout']
# No holdout observations enter the search or policy choice.
def measure(rs,p):
 predictions=[(r,decision_from_scores(r['positive'],r['negative'],p).status) for r in rs]
 pos=[(r,s) for r,s in predictions if r['expected_domain']=='IN_DOMAIN'];neg=[(r,s) for r,s in predictions if r['expected_domain']=='OUT_OF_DOMAIN']
 return dict(queries=len(rs),positive_images=len(pos),negative_images=len(neg),accepted_positive=sum(s=='IN_DOMAIN' for r,s in pos),false_acceptances=sum(s=='IN_DOMAIN' for r,s in neg),positive_acceptance=sum(s=='IN_DOMAIN' for r,s in pos)/len(pos) if pos else None,false_rejection_rate=sum(s!='IN_DOMAIN' for r,s in pos)/len(pos) if pos else None,out_of_domain_rejection_rate=sum(s=='OUT_OF_DOMAIN' for r,s in neg)/len(neg) if neg else None,false_acceptance_rate=sum(s=='IN_DOMAIN' for r,s in neg)/len(neg) if neg else None,ambiguous=sum(s=='AMBIGUOUS' for r,s in predictions))
choices=[]
for minimum in np.arange(.03,.251,.01):
 for margin in np.arange(.005,.101,.005):
  p=dict(minimum_positive_similarity=float(minimum),minimum_positive_gap=float(margin),minimum_negative_gap=.02)
  m=measure(validation,p)
  if m['false_acceptances']==0 and m['accepted_positive']>0:choices.append((m['accepted_positive'],-float(minimum),-float(margin),p))
assert choices,'No validation policy with nonzero flower acceptance and no OOD acceptance; remain BLOCKED'
policy=max(choices,key=lambda x:x[:3])[-1];v=measure(validation,policy);h=measure(holdout,policy)
_,digest=prototypes();report=dict(scope='Domain semantic admission only, not catalog retrieval/species or true provider certification',manifest_sha256=sha256(MANIFEST.read_bytes()).hexdigest(),prototype_sha256=digest,policy=policy,validation=v,holdout=h,session_init_ms=init_ms,latency_p50_ms=float(np.median([r['latency_ms'] for r in observations])),latency_p95_ms=float(np.percentile([r['latency_ms'] for r in observations],95)),limits=['Hard derivatives stay with source family; no holdout fitting.','Scores are paired text-image semantic support, not confidence probabilities.','Retrieval Top1/Precision@K and browser memory require separate evidence.'])
report['status']='PASS_SCOPED_DOMAIN' if h['false_acceptances']==0 and h['positive_acceptance'] is not None and h['positive_acceptance']>=.8 else 'BLOCKED_HOLDOUT'
(OUT/'domain-evaluation.json').write_text(json.dumps(report,indent=2),encoding='utf8')
policy.update(version='siglip2-domain-v1',qualified=report['status']=='PASS_SCOPED_DOMAIN',prototype_sha256=digest,validation=v,holdout=h,manifest_sha256=report['manifest_sha256'],evaluation_sha256=sha256((OUT/'domain-evaluation.json').read_bytes()).hexdigest())
(ROOT/'backend/app/services/image_domain_policy.json').write_text(json.dumps(policy,indent=2)+'\n',encoding='utf8');print(json.dumps(report),flush=True)
