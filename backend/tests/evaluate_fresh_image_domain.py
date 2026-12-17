"""Evaluate a frozen new split once; never fit or change classifier artifacts."""
import argparse,json,hashlib,time,statistics,datetime,ctypes
from pathlib import Path
import numpy as np
import onnxruntime as ort
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('manifest',type=Path);p.add_argument('--split',choices=['validation','holdout'],required=True);p.add_argument('--selection',type=Path,required=True);args=p.parse_args()
h=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
manifest=json.loads(args.manifest.read_text(encoding='utf8'));assert manifest.get('status') in {'FROZEN','FROZEN_VISUALLY_REVIEWED','FROZEN_NEW_HOLDOUT'},manifest.get('status')
selection=json.loads(args.selection.read_text());folder=ROOT/'output/marketplace-upgrade/domain-optimization';prototype=folder/'prototypes-candidate.json'
assert h(prototype)==selection['prototype_sha256'];policy=selection['policy'];pack=json.loads(prototype.read_text());rows=[r for r in manifest['rows'] if r['split']==args.split];assert rows
MODEL=Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade/siglip2-model/vision_model_q4.onnx');assert h(MODEL)==pack['image_weights_sha256']
opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
start=time.perf_counter();session=ort.InferenceSession(str(MODEL),sess_options=opts,providers=['CPUExecutionProvider']);initialization_ms=(time.perf_counter()-start)*1000
protos={d:np.asarray([r['vector'] for r in pack['prototypes'] if r['domain']==d],dtype=np.float64) for d in ['IN_DOMAIN','OUT_OF_DOMAIN']}
def embed(image):
 source=np.asarray(ImageOps.exif_transpose(image).convert('RGBA'),dtype=np.float32);source=source[:,:,:3]*(source[:,:,3:4]/255)+255-source[:,:,3:4]
 height,width=source.shape[:2];xs=np.clip((np.arange(224)+.5)*width/224-.5,0,width-1);ys=np.clip((np.arange(224)+.5)*height/224-.5,0,height-1)
 x0=xs.astype(int);x1=np.minimum(x0+1,width-1);dx=(xs-x0)[None,:,None];y0=ys.astype(int);y1=np.minimum(y0+1,height-1);dy=(ys-y0)[:,None,None]
 top=source[y0[:,None],x0[None,:]]*(1-dx)+source[y0[:,None],x1[None,:]]*dx;bottom=source[y1[:,None],x0[None,:]]*(1-dx)+source[y1[:,None],x1[None,:]]*dx
 pixels=((top*(1-dy)+bottom*dy)/127.5-1).astype(np.float32).transpose(2,0,1)[None,...];vector=session.run(['pooler_output'],{'pixel_values':pixels})[0].reshape(-1);return vector/np.linalg.norm(vector)
results=[]
for row in rows:
 file=Path(row['path']);file=file if file.is_absolute() else args.manifest.parent/file
 assert h(file)==row['sha256'];started=time.perf_counter()
 with Image.open(file) as im:vector=embed(im)
 embedding_ms=(time.perf_counter()-started)*1000;started=time.perf_counter()
 positive=float(np.max(protos['IN_DOMAIN']@vector));negative=float(np.max(protos['OUT_OF_DOMAIN']@vector))
 status='OUT_OF_DOMAIN' if negative-positive>=policy['minimum_negative_gap'] else 'IN_DOMAIN' if positive>=policy['minimum_positive_similarity'] and positive-negative>=policy['minimum_positive_gap'] else 'AMBIGUOUS'
 results.append({'id':row['id'],'source_group':row['source_group'],'sha256':row['sha256'],'expected_domain':row['expected_domain'],'category':row['category'],'derived':row.get('derived',False),'status':status,'positive':positive,'negative':negative,'embedding_ms':embedding_ms,'domain_ms':(time.perf_counter()-started)*1000,'vector':vector.tolist()})
 if len(results)%25==0:print(json.dumps({'split':args.split,'done':len(results),'total':len(rows)}),flush=True)
positive=[r for r in results if r['expected_domain']=='IN_DOMAIN'];negative=[r for r in results if r['expected_domain']=='OUT_OF_DOMAIN'];cm={label:{s:sum(r['expected_domain']==label and r['status']==s for r in results) for s in ['IN_DOMAIN','OUT_OF_DOMAIN','AMBIGUOUS']} for label in ['IN_DOMAIN','OUT_OF_DOMAIN','AMBIGUOUS','LOW_QUALITY_IMAGE']}
lat=[r['embedding_ms']+r['domain_ms'] for r in results];memory={}
if hasattr(ctypes,'windll'):
 class Counters(ctypes.Structure):_fields_=[('cb',ctypes.c_ulong),('PageFaultCount',ctypes.c_ulong)]+[(k,ctypes.c_size_t) for k in ['PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage']]
 ctypes.windll.kernel32.GetCurrentProcess.restype=ctypes.c_void_p
 ctypes.windll.psapi.GetProcessMemoryInfo.argtypes=[ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_ulong]
 c=Counters();c.cb=ctypes.sizeof(c)
 if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(),ctypes.byref(c),c.cb):memory={'working_set_bytes':c.WorkingSetSize,'peak_working_set_bytes':c.PeakWorkingSetSize,'scope':'Whole offline Python/ORT process, not browser memory'}
report={'created':datetime.datetime.now(datetime.timezone.utc).isoformat(),'scope':'Frozen fresh split; actual pinned CPU ONNX inference, no fitting or active policy change. Domain confidence only, not product-match accuracy.','manifest_sha256':h(args.manifest),'selection_sha256':h(args.selection),'prototype_sha256':h(prototype),'model_sha256':h(MODEL),'split':args.split,'policy':policy,'counts':{'images':len(results),'flower':len(positive),'ood':len(negative)},'confusion_matrix':cm,'false_acceptances':sum(r['status']=='IN_DOMAIN' for r in negative),'false_rejections':sum(r['status']!='IN_DOMAIN' for r in positive),'false_rejection_rate':sum(r['status']!='IN_DOMAIN' for r in positive)/len(positive) if positive else None,'latency_ms':{'model_initialization':initialization_ms,'p50':statistics.median(lat),'p95':float(np.quantile(lat,.95))},'memory':memory,'observations':results}
out=folder/('fresh-'+args.split+'-evaluation.json');assert not out.exists(),'Preserve the first frozen evaluation; never overwrite it'
out.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='observations'}),flush=True)
