"""Offline paired SigLIP text prototypes; no runtime model/provider/DB operation.
Run with the existing ONNX evaluation venv. Public weights must already be cached.
"""
import hashlib,json,sys
from pathlib import Path
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer
ROOT=Path(__file__).resolve().parents[2]
MODEL=Path(sys.argv[1]) if len(sys.argv)>1 else Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/siglip2-model')
TEXT_SHA='3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400'
TOKEN_SHA='cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322'
for name,expected in [('text_model_quantized.onnx',TEXT_SHA),('tokenizer.json',TOKEN_SHA)]:
 assert hashlib.sha256((MODEL/name).read_bytes()).hexdigest()==expected
positive=['a bouquet of fresh flowers','a flower arrangement in a vase','a basket of flowers','a flowering plant','a single flower','roses','lilies','daisies','tulips','orchids','sunflowers','artificial decorative flowers','a person holding a bouquet of flowers']
negative=['a motorcycle','a car','a truck','a computer','a mobile phone','a person without flowers','a dog','a cat','a bird','food on a plate','a printed document','text on a screen','a blank wall','random noise','an office desk','a landscape without flowers','a green tree','a handbag','a pair of shoes','a toy','a logo','a building','a road','a kitchen appliance','a fish','an insect','a horse','a bicycle','a chair','a book','a bowl of fruit','a green leaf without flowers','a painting without flowers','a clothing item']
# Paired SigLIP towers expose final pooler_output in the shared768-dimensional
# contrastive space. No CLIP projection matrix is omitted or transplanted.
tokenizer=Tokenizer.from_file(str(MODEL/'tokenizer.json'));tokenizer.enable_truncation(max_length=64);tokenizer.enable_padding(length=64,pad_id=1,pad_token='<pad>')
opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
session=ort.InferenceSession(str(MODEL/'text_model_quantized.onnx'),sess_options=opts,providers=['CPUExecutionProvider'])
assert [(x.name,x.type) for x in session.get_inputs()]==[('input_ids','tensor(int64)')]
assert next(x for x in session.get_outputs() if x.name=='pooler_output').shape[-1]==768
rows=[]
for domain,concepts in [('IN_DOMAIN',positive),('OUT_OF_DOMAIN',negative)]:
 for concept in concepts:
  prompts=[f'a photo of {concept}.',f'a close-up photo of {concept}.',f'an image of {concept}.']
  ids=np.asarray([x.ids for x in tokenizer.encode_batch(prompts)],dtype=np.int64)
  vectors=session.run(['pooler_output'],{'input_ids':ids})[0];vectors=vectors/np.linalg.norm(vectors,axis=1,keepdims=True)
  value=vectors.mean(axis=0);value=value/np.linalg.norm(value)
  rows.append(dict(domain=domain,concept=concept,prompts=prompts,vector=value.tolist()))
value=dict(version='siglip2-domain-prototypes-v1',image_weights_sha256='03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa',text_weights_sha256=TEXT_SHA,tokenizer_sha256=TOKEN_SHA,model_revision='dedd1e35000301332db9d8d769b3c0f9d5af72ad',license='Apache-2.0',source='https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX',shared_output='pooler_output',dimensions=768,prototypes=rows)
out=ROOT/'backend/app/services/image_domain_prototypes.json';out.write_text(json.dumps(value,indent=2)+'\n',encoding='utf8',newline='\n');print(json.dumps(dict(path=str(out),sha256=hashlib.sha256(out.read_bytes()).hexdigest(),count=len(rows))))
