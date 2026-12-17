"""Stage attribution on frozen observations. Diagnostic only; never fit a policy."""
import os,secrets,json,math,sys,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'backend'))
for key in ('JWT_SECRET','DELIVERY_OTP_SECRET','DELIVERY_OTP_LEGACY_SECRET'):os.environ.setdefault(key,secrets.token_hex(32))
os.environ.update(APP_ENV='test',DATABASE_URL='sqlite:///:memory:')
from app.services.image_domain_service import classify_image_domain,prototypes
from app.services.image_search_service import validate_search_image
from PIL import Image,ImageOps,ImageDraw
B=ROOT/'output/marketplace-upgrade/image-domain';obs=json.loads((B/'domain-observations.json').read_text());manifest=json.loads((B/'manifest.json').read_text());rows={r['id']:r for r in manifest['rows']};pack,_=prototypes();failures=[]
for r in obs:
 if r['split']=='holdout' and r['expected_domain']=='IN_DOMAIN' and classify_image_domain(r['vector']).status!='IN_DOMAIN':
  row=rows[r['id']];raw=Path(row['path']).read_bytes();quality=validate_search_image(raw,'image/png' if row['path'].endswith('.png') else 'image/jpeg')
  concepts=sorted([{'domain':p['domain'],'concept':p['concept'],'score':math.fsum(a*b for a,b in zip(r['vector'],p['vector']))} for p in pack['prototypes']],key=lambda p:-p['score'])
  failures.append(dict(id=r['id'],path=row['path'],category=r['category'],derived=row['derived'],domain_status=classify_image_domain(r['vector']).status,quality=quality,primary_cause='DOMAIN_CLASSIFIER',metadata='NOT_REACHED: no catalog lookup',product_similarity='NOT_REACHED',species_color='NOT_EVALUATED',catalog_filters='NOT_REACHED',top_concepts=concepts[:5]))
canvas=Image.new('RGB',(900,((len(failures)+3)//4)*220),'white');draw=ImageDraw.Draw(canvas)
for i,r in enumerate(failures):
 with Image.open(r['path']) as im:
  im=ImageOps.exif_transpose(im).convert('RGB');im.thumbnail((210,170));x=(i%4)*225;y=(i//4)*220;canvas.paste(im,(x,y));draw.text((x,y+174),str(i+1)+': '+r['category'],fill='black');draw.text((x,y+190),r['domain_status'],fill='black')
canvas.save(B/'rejection-diagnostics-contact.jpg')
(B/'rejection-diagnostics.json').write_text(json.dumps({'scope':'Old holdout diagnostic only, not training or new independent acceptance','manifest_sha256':hashlib.sha256((B/'manifest.json').read_bytes()).hexdigest(),'count':len(failures),'cases':failures},indent=2)+'\n',encoding='utf8')
print(json.dumps({'rejected':len(failures),'quality_also_low':sum(bool(r['quality']['status']) for r in failures)}))
