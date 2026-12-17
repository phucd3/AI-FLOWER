"""Generic prompt-coverage experiment; independent of image IDs or holdout scores.
Produces an OFFLINE candidate only, never writes active application policy.
"""
from pathlib import Path
import hashlib,json,sys
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer
ROOT=Path(__file__).resolve().parents[2];MODEL=Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/siglip2-model')
OUT=ROOT/'output/marketplace-upgrade/domain-optimization';OUT.mkdir(exist_ok=True)
base=json.loads((ROOT/'backend/app/services/image_domain_prototypes.json').read_text())
for name,key in [('text_model_quantized.onnx','text_weights_sha256'),('tokenizer.json','tokenizer_sha256')]:assert hashlib.sha256((MODEL/name).read_bytes()).hexdigest()==base[key]
# Negation-bearing text can represent flower content itself in a contrastive
# embedding. Replace descriptions with direct unrelated visual concepts.
replace={'a person without flowers':'a portrait of a person','a landscape without flowers':'a landscape of grass and mountains','a green leaf without flowers':'plain green leaves','a painting without flowers':'an abstract painting'}
extra=['a dandelion flower','a dandelion seed head','wildflowers in grass','a field of blooming flowers','a bee on a flower','flowers with green leaves','a person carrying flowers','a bouquet held in a persons hands','an arrangement of silk flowers','a preserved dried flower arrangement','a close-up of flower petals','a floral wreath','a screenshot of a flower product']
concepts=[(p['domain'],replace.get(p['concept'],p['concept'])) for p in base['prototypes']]+[('IN_DOMAIN',p) for p in extra]
tokenizer=Tokenizer.from_file(str(MODEL/'tokenizer.json'));tokenizer.enable_truncation(max_length=64);tokenizer.enable_padding(length=64,pad_id=1,pad_token='<pad>')
opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
session=ort.InferenceSession(str(MODEL/'text_model_quantized.onnx'),sess_options=opts,providers=['CPUExecutionProvider']);rows=[]
for domain,concept in concepts:
 prompts=[f'a photo of {concept}.',f'a close-up photo of {concept}.',f'an image of {concept}.'];ids=np.asarray([x.ids for x in tokenizer.encode_batch(prompts)],dtype=np.int64)
 vectors=session.run(['pooler_output'],{'input_ids':ids})[0];vectors/=np.linalg.norm(vectors,axis=1,keepdims=True);value=vectors.mean(axis=0);value/=np.linalg.norm(value)
 rows.append(dict(domain=domain,concept=concept,prompts=prompts,vector=value.tolist()))
base.update(version='siglip2-domain-prototypes-v2-candidate',prototypes=rows)
(OUT/'prototypes-candidate.json').write_text(json.dumps(base,indent=2)+'\n',encoding='utf8')
print(json.dumps({'status':'OFFLINE_CANDIDATE_NOT_QUALIFIED','concepts':len(rows),'sha256':hashlib.sha256((OUT/'prototypes-candidate.json').read_bytes()).hexdigest()}))
