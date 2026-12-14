"""Offline calibration, group-disjoint holdout; never accesses LIVE or an API."""
from pathlib import Path
from hashlib import sha256
import json, sys, time
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps, ImageEnhance

ROOT=Path(__file__).resolve().parents[2]
SOURCE=Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade')
OUT=ROOT/'output/marketplace-upgrade/image-accuracy'
OUT.mkdir(parents=True,exist_ok=True)
MODEL=SOURCE/'siglip2-model/vision_model_q4.onnx'
assert sha256(MODEL.read_bytes()).hexdigest()=='03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa'
manifest=json.loads((SOURCE/'catalog-image-manifest.json').read_text(encoding='utf-8-sig'))
negative=json.loads((SOURCE/'vision-holdout/cases-reviewed.json').read_text(encoding='utf-8-sig'))
groups=sorted(set(r['image_sha256'] for r in manifest))
assert len(groups)>=6
validation_groups=set(groups[::2]);holdout_groups=set(groups)-validation_groups
assert not validation_groups&holdout_groups
options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
session=ort.InferenceSession(str(MODEL),sess_options=options,providers=['CPUExecutionProvider'])
def vector(image):
    rgba=np.asarray(ImageOps.exif_transpose(image).convert('RGBA'),dtype=np.float32)
    source=rgba[:,:,:3]*(rgba[:,:,3:4]/255)+255-rgba[:,:,3:4]
    height,width=source.shape[:2]
    xs=np.clip((np.arange(224)+.5)*width/224-.5,0,width-1)
    ys=np.clip((np.arange(224)+.5)*height/224-.5,0,height-1)
    x0=xs.astype(int);x1=np.minimum(x0+1,width-1);dx=(xs-x0)[None,:,None]
    y0=ys.astype(int);y1=np.minimum(y0+1,height-1);dy=(ys-y0)[:,None,None]
    top=source[y0[:,None],x0[None,:]]*(1-dx)+source[y0[:,None],x1[None,:]]*dx
    bottom=source[y1[:,None],x0[None,:]]*(1-dx)+source[y1[:,None],x1[None,:]]*dx
    pixels=((top*(1-dy)+bottom*dy)/127.5-1).astype(np.float32).transpose(2,0,1)[None,...]
    outputs=session.run(None,{'pixel_values':pixels})
    result=next(a for d,a in zip(session.get_outputs(),outputs) if d.name in ('pooler_output','image_embeds')).reshape(-1)
    assert len(result)==768 and np.all(np.isfinite(result))
    return result/np.linalg.norm(result)
catalog={};images={};observations=[]
for row in manifest:
    raw=(SOURCE/'catalog-images'/row['file']).read_bytes()
    assert sha256(raw).hexdigest()==row['image_sha256']
    if row['image_sha256'] not in catalog:
        image=Image.open(SOURCE/'catalog-images'/row['file']).convert('RGB')
        images[row['image_sha256']]=image.copy();catalog[row['image_sha256']]=vector(image)
def observe(case_id,image,relevant,split,kind,source_hash):
    value=vector(image);rank=sorted(((k,float(value@v)) for k,v in catalog.items()),key=lambda x:(-x[1],x[0]))
    observations.append(dict(id=case_id,relevant=relevant,split=split,kind=kind,source_sha256=source_hash,
                             top_group=rank[0][0],top=rank[0][1],gap=rank[0][1]-rank[1][1],rank=rank))
for group,image in images.items():
    split='validation' if group in validation_groups else 'holdout'
    w,h=image.size
    variants={'original':image,'resize':image.resize((max(32,w//2),max(32,h//2))),
              'crop':image.crop((int(w*.07),int(h*.07),int(w*.93),int(h*.93))),
              'light':ImageEnhance.Brightness(image).enhance(1.12 if split=='validation' else .88),
              'quality':image.resize((max(32,w//3),max(32,h//3))).resize((w,h))}
    for kind,value in variants.items():observe(group[:8]+'-'+kind,value,group,split,kind,group)
for index,row in enumerate(sorted(negative,key=lambda r:r['sha256'])):
    raw=(SOURCE/'vision-holdout'/row['id']).read_bytes();assert sha256(raw).hexdigest()==row['sha256']
    # Same-photo derivatives are positives even when held in an earlier generic
    # vision benchmark. Never mislabel a catalogue image as a negative.
    if row['sha256'] in catalog:
        continue  # Already included in its family split; never leak a holdout family into validation.
    observe(row['id'],Image.open(SOURCE/'vision-holdout'/row['id']),None,
            'validation' if index%2==0 else 'holdout','external',row['sha256'])
train=[x for x in observations if x['split']=='validation']
def metrics(rows,threshold,gap):
    accepted=[r for r in rows if r['top']>=threshold and r['gap']>=gap]
    positives=[r for r in rows if r['relevant'] is not None];negatives=[r for r in rows if r['relevant'] is None]
    correct=[r for r in accepted if r['top_group']==r['relevant']]
    wrong=[r for r in accepted if r['top_group']!=r['relevant']]
    return dict(queries=len(rows),positives=len(positives),negatives=len(negatives),accepted=len(accepted),correct=len(correct),
                false_positives=len(wrong),top1_accuracy=sum(r['top_group']==r['relevant'] for r in positives)/len(positives),
                accepted_precision=len(correct)/len(accepted) if accepted else None,
                precision_at_k='All returned products belong to the accepted image family; counted per query family, no fixed K filler',
                positive_acceptance=len(correct)/len(positives),negative_rejection=sum(r not in accepted for r in negatives)/len(negatives),
                false_positive_rate=sum(r in wrong for r in negatives)/len(negatives))
# Threshold candidates come only from validation observations. Holdout is not
# consulted or refit; failure remains a release blocker rather than a waiver.
thresholds=sorted({float(np.nextafter(r['top'],np.inf)) for r in train if r['relevant'] is None}|{r['top'] for r in train if r['relevant']})
gaps=sorted({0.0}|{float(np.nextafter(r['gap'],np.inf)) for r in train if r['relevant'] is None})
choices=[]
for threshold in thresholds:
 for gap in gaps:
    m=metrics(train,threshold,gap)
    if m['false_positives']==0 and m['correct']:
        choices.append((m['correct'],threshold,gap))
assert choices,'No safe validation policy; keep visual search unqualified'
_,threshold,gap=max(choices)
report={'model_sha256':sha256(MODEL.read_bytes()).hexdigest(),'scope':'Existing licensed public catalogue and independently reviewed vision photos; CPU workstation, no provider, no Railway qualification',
        'dataset_split':'Catalogue image SHA groups disjoint; transformed family stays in same split. External photo SHA sorted alternating, frozen before fitting.',
        'validation_groups':sorted(validation_groups),'holdout_groups':sorted(holdout_groups),'threshold':threshold,'gap':gap,
        'validation':metrics(train,threshold,gap),'holdout':metrics([x for x in observations if x['split']=='holdout'],threshold,gap),
        'observations':observations,'source_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
        'limits':['Seven unique catalogue images; not broad flower species recognition.','Original source photos and transformations do not prove all real-world lighting/background/crop cases.',
                  'Product metadata may disagree with the same image; never infer taxonomy correctness from an image hash.']}
report['status']='PASS_SCOPED_PRECISION_VALIDATION_AND_HOLDOUT' if report['holdout']['false_positives']==0 and report['holdout']['positive_acceptance']>=.8 else 'BLOCKED_HOLDOUT'
(OUT/'calibration.json').write_bytes((json.dumps(report,indent=2)+'\n').encode())
print(json.dumps({k:report[k] for k in ['status','threshold','gap','validation','holdout']}),flush=True)
if report['status'].startswith('PASS'):
    policy={'version':'siglip2-catalog-family-precision-v1','weights_sha256':report['model_sha256'],
            'minimum_similarity':threshold,'minimum_gap':gap,'calibration_sha256':sha256((OUT/'calibration.json').read_bytes()).hexdigest(),
            'validation_queries':report['validation']['queries'],'holdout_queries':report['holdout']['queries'],
            'holdout_false_positives':0,'scope':'Small group-disjoint catalogue-family validation; not species recognition'}
    (ROOT/'backend/app/services/image_match_policy.json').write_bytes((json.dumps(policy,indent=2)+'\n').encode())
raise SystemExit(0 if report['status'].startswith('PASS') else 1)
