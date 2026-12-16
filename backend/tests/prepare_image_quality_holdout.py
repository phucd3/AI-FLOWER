"""Fresh quality holdout, selected without viewing classifier/quality outputs."""
from pathlib import Path
import tarfile,json,hashlib,io,datetime
from PIL import Image,ImageOps,ImageFilter,ImageDraw
from image_domain_dataset import phash

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'output/marketplace-upgrade/image-domain'
OUT=BASE/'quality-holdout'
OUT.mkdir(exist_ok=True)
manifest=json.loads((BASE/'manifest.json').read_text(encoding='utf8'))
old_hash={r['sha256'] for r in manifest['rows']}
old_phash=[phash(Path(r['path'])) for r in manifest['rows']]
used=set(old_hash);other=list(old_phash);rows=[]
with tarfile.open(BASE/'flowers.tgz') as archive:
    license=archive.extractfile('flower_photos/LICENSE.txt').read().decode()
    for category in ['daisy','dandelion','roses','sunflowers','tulips']:
        candidates=sorted([m for m in archive.getmembers() if m.name.startswith('flower_photos/'+category+'/') and m.name.endswith('.jpg')],key=lambda m:hashlib.sha256(('fresh-quality-holdout-v1:'+m.name).encode()).hexdigest())
        selected=0
        for member in candidates:
            raw=archive.extractfile(member).read();digest=hashlib.sha256(raw).hexdigest()
            if digest in used:continue
            image=ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert('RGB')
            path=OUT/('clear-'+Path(member.name).name);path.write_bytes(raw)
            blurred=image.filter(ImageFilter.GaussianBlur(radius=max(image.size)/18))
            blur=OUT/('blur-'+Path(member.name).stem+'.png');blurred.save(blur)
            hashes=[phash(path),phash(blur)]
            if any((value^prev).bit_count()<=8 for value in hashes for prev in other):
                path.unlink();blur.unlink();continue
            group='fresh-tf:'+member.name
            credit=next(line for line in license.splitlines() if Path(member.name).name in line)
            for name,expected,derived in [(path,'IN_DOMAIN',False),(blur,'LOW_QUALITY_IMAGE',True)]:
                rows.append(dict(id=name.stem,path=str(name.resolve()),sha256=hashlib.sha256(name.read_bytes()).hexdigest(),source_group=group,leakage_group=hashlib.sha256(group.encode()).hexdigest(),split='quality_holdout',expected_domain=expected,category=category,derived=derived,license='CC BY 2.0',author=credit,source_url='https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz',review_status='PENDING_VISUAL_REVIEW'))
            used.add(digest);other.extend(hashes);selected+=1
            if selected==4:break
        assert selected==4,category
report=dict(status='PROVISIONAL_QUALITY_HOLDOUT',original_manifest_sha256=hashlib.sha256((BASE/'manifest.json').read_bytes()).hexdigest(),selection='First four per category in salted-name SHA order, original/blur both dHash distance>8 from all320 and previously selected families; no model/quality gate outputs inspected',created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),rows=rows)
(OUT/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf8')
for start in [0,20]:
    canvas=Image.new('RGB',(1000,800),'white');draw=ImageDraw.Draw(canvas)
    for n,row in enumerate(rows[start:start+20]):
        im=Image.open(row['path']).convert('RGB');im.thumbnail((190,160));x=(n%5)*200;y=(n//5)*200;canvas.paste(im,(x,y));draw.text((x,y+165),str(start+n)+' '+row['expected_domain'],fill='black')
    canvas.save(OUT/('contact-'+str(start)+'.jpg'))
print('Prepared40qualityrows20independentfamilies')
