"""Offline licensed domain benchmark; labels require explicit visual review.

No provider or LIVE access. Derived hard cases remain in the source family.
"""
from pathlib import Path
import csv, json, hashlib, tarfile, urllib.request, concurrent.futures
from PIL import Image, ImageDraw, ImageFilter, ImageOps

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'output/marketplace-upgrade/image-domain'
IMAGES=OUT/'images'
TF_URL='https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz'
CLASSES=['Motorcycle','Car','Computer monitor','Mobile phone','Person','Cat','Dog','Food','Book','Computer mouse']

def digest(raw): return hashlib.sha256(raw).hexdigest()

def fetch(url,path):
    if not path.exists():
        with urllib.request.urlopen(url,timeout=45) as r: raw=r.read(12*1024*1024)
        with Image.open(__import__('io').BytesIO(raw)) as image: image.verify()
        path.write_bytes(raw)
    return path

def phash(path):
    with Image.open(path) as im:
        thumb=im.convert('L').resize((9,8));reader=getattr(thumb,'get_flattened_data',None) or thumb.getdata;vals=list(reader())
    return sum((vals[y*9+x]>vals[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))

def build():
    IMAGES.mkdir(parents=True,exist_ok=True); rows=[]
    def add(path,group,domain,category,source,author,license,derived=False):
        rows.append(dict(id=path.stem,path=str(path.resolve()),source_group=group,
            expected_domain=domain,category=category,sha256=digest(path.read_bytes()),
            source_url=source,author=author,license=license,derived=derived,
            review_status='SOURCE_ANNOTATION_PENDING_VISUAL_REVIEW'))
    with tarfile.open(OUT/'flowers.tgz') as archive:
        lic=archive.extractfile('flower_photos/LICENSE.txt').read().decode()
        (OUT/'tensorflow-LICENSE.txt').write_text(lic,encoding='utf8')
        for category in ['daisy','dandelion','roses','sunflowers','tulips']:
            members=sorted([m for m in archive.getmembers() if m.name.startswith('flower_photos/'+category+'/') and m.name.endswith('.jpg')],key=lambda x:digest(x.name.encode()))[:24]
            for m in members:
                path=IMAGES/('tf-'+category+'-'+Path(m.name).name);path.write_bytes(archive.extractfile(m).read())
                credits=next((line for line in lic.splitlines() if Path(m.name).name in line),'')
                if not credits:raise RuntimeError('Missing per-image attribution '+m.name)
                add(path,'tf:'+m.name,'IN_DOMAIN',category,TF_URL,credits,'CC BY 2.0; see tensorflow-LICENSE.txt')
    names=dict(csv.reader((OUT/'oi-classes.csv').open(encoding='utf8'))); labels={}
    for row in csv.DictReader((OUT/'oi-labels.csv').open(encoding='utf8')):
        if row['Confidence']=='1':labels.setdefault(row['ImageID'],set()).add(names[row['LabelName']])
    metadata={r['ImageID']:r for r in csv.DictReader((OUT/'oi-validation-images.csv').open(encoding='utf8'))}
    selected=set(); jobs=[]
    for category in CLASSES:
        choices=[key for key,tags in labels.items() if category in tags and not tags.intersection({'Flower','Common sunflower','Flowerpot'}) and key not in selected and metadata[key]['License']=='https://creativecommons.org/licenses/by/2.0/']
        for key in sorted(choices,key=lambda x:digest(x.encode()))[:12]:selected.add(key);jobs.append((key,category,'OUT_OF_DOMAIN'))
    hard=[key for key,tags in labels.items() if 'Flower' in tags and 'Person' in tags and key not in selected and metadata[key]['License']=='https://creativecommons.org/licenses/by/2.0/']
    for key in sorted(hard,key=lambda x:digest(x.encode()))[:10]:jobs.append((key,'person-with-flowers','IN_DOMAIN'))
    def download(job):
        key,category,domain=job;meta=metadata[key];path=IMAGES/('oi-'+key+'.jpg')
        try:fetch('https://s3.amazonaws.com/open-images-dataset/validation/'+key+'.jpg',path)
        except Exception as e:return {'error':type(e).__name__,'id':key}
        return dict(path=path,group='oi:'+key,domain=domain,category=category,source=meta['OriginalLandingURL'],author=meta['Author'],license=meta['License'])
    failures=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for value in executor.map(download,jobs):
            if 'error' in value:failures.append(value)
            else:add(**value)
    for index,row in enumerate([r for r in rows if r['id'].startswith('tf-')][:50]):
        with Image.open(row['path']) as im:
            im=ImageOps.exif_transpose(im).convert('RGB');w,h=im.size
            if index<20:kind='blur';changed=im.filter(ImageFilter.GaussianBlur(radius=max(w,h)/18));domain='LOW_QUALITY_IMAGE'
            elif index<35:kind='crop';changed=im.crop((int(.2*w),int(.2*h),int(.8*w),int(.8*h)));domain='IN_DOMAIN'
            else:
                kind='screenshot';changed=Image.new('RGB',(w+24,h+80),'#eeeeee');changed.paste(im,(12,50));ImageDraw.Draw(changed).text((12,12),'Synthetic browser frame',fill='black');domain='IN_DOMAIN'
            path=IMAGES/(row['id']+'-'+kind+'.png');changed.save(path)
            add(path,row['source_group'],domain,kind,row['source_url'],row['author'],row['license'],True)
    for filename in ['Fake-flowers.JPG.metadata.json','Artificial-flowers-rose.jpg.metadata.json']:
        metadata_file=OUT/filename
        if not metadata_file.exists():continue
        page=next(iter(json.loads(metadata_file.read_text(encoding='utf8'))['query']['pages'].values()))
        info=page['imageinfo'][0];ext=info['extmetadata'];path=IMAGES/('commons-'+filename.split('.')[0]+'.jpg')
        try:fetch(info['url'],path)
        except Exception as e:
            failures.append({'id':page['title'],'error':type(e).__name__,'scope':'artificial-flowers download unavailable'});continue
        add(path,'commons:'+page['title'],'AMBIGUOUS','artificial-flowers',info['descriptionurl'],ext['Artist']['value'],ext['LicenseShortName']['value'])
    for index in range(10):
        path=IMAGES/('synthetic-document-'+str(index)+'.png')
        image=Image.new('RGB',(360,480),'white');draw=ImageDraw.Draw(image)
        draw.text((30,30),'SYNTHETIC QA DOCUMENT '+str(index),fill='black')
        for line in range(12):draw.text((30,75+line*25),'Test row '+str(line)+' 1234567890 '*3,fill='black')
        image.save(path);add(path,'synthetic-doc-template','OUT_OF_DOMAIN','document','generated-offline','AI FLOWER QA','CC0 synthetic fixture',True)
    import random
    for index in range(10):
        rng=random.Random(20261216+index);path=IMAGES/('synthetic-noise-'+str(index)+'.png')
        image=Image.frombytes('RGB',(224,224),rng.randbytes(224*224*3));image.save(path)
        add(path,'synthetic-noise-generator','LOW_QUALITY_IMAGE','noise','generated-offline','AI FLOWER QA','CC0 synthetic fixture',True)
    parent=list(range(len(rows)))
    def find(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    def union(i,j):parent[find(i)]=find(j)
    hashes=[phash(Path(r['path'])) for r in rows]
    for i in range(len(rows)):
        for j in range(i):
            if rows[i]['source_group']==rows[j]['source_group'] or rows[i]['sha256']==rows[j]['sha256'] or (hashes[i]^hashes[j]).bit_count()<=8:union(i,j)
    components={}
    for i,row in enumerate(rows):components.setdefault(find(i),[]).append(row['source_group'])
    for i,row in enumerate(rows):
        row['leakage_group']=digest('|'.join(sorted(set(components[find(i)]))).encode())
        row['split']='validation' if int(row['leakage_group'][:8],16)%2==0 else 'holdout'
    reviews_path=OUT/'visual-reviews.json'
    reviews=json.loads(reviews_path.read_text(encoding='utf8')) if reviews_path.exists() else {}
    for row in rows:
        review=reviews.get(row['id'])
        if review and review['sha256']==row['sha256']:row.update(review)
        if row['category'] in ['document','noise']:row['split']='holdout'
    report=dict(schema_version=1,status='PROVISIONAL_REQUIRES_VISUAL_REVIEW',source_license_pages=['https://www.tensorflow.org/tutorials/load_data/images','https://storage.googleapis.com/openimages/web/download_v7.html'],grouping='Original family plus exact SHA and transitive dHash Hamming<=8; split frozen before evaluation',limitations=['Source labels are not a visual review','Artificial flowers download may be unavailable; inspect failures','Blur/crop/screenshot are explicit derivatives, not independent photos','Domain benchmark is not product identity retrieval benchmark'],failures=failures,rows=rows)
    groups=[{r['leakage_group'] for r in rows if r['split']==split} for split in ['validation','holdout']]
    assert not groups[0]&groups[1], 'Near-duplicate/source family crosses split'
    if all(r['review_status']=='CONTACT_SHEET_VISUAL_REVIEW_COMPLETE' for r in rows):
        report['status']='FROZEN_VISUALLY_REVIEWED_DOMAIN_BENCHMARK'
    report['independent_photos']=sum(not r['derived'] for r in rows)
    report['grouping']+='; authored document/noise generator families are mandatory holdout-only'
    (OUT/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    for start in range(0,len(rows),50):
        page=Image.new('RGB',(1200,1100),'white');draw=ImageDraw.Draw(page)
        for k,row in enumerate(rows[start:start+50]):
            im=Image.open(row['path']).convert('RGB');im.thumbnail((145,125));x=(k%8)*150;y=(k//8)*155;page.paste(im,(x,y));draw.text((x,y+130),str(start+k)+' '+row['category'][:17],fill='black')
        page.save(OUT/('contact-'+str(start//50)+'.jpg'))
    print(json.dumps({'rows':len(rows),'independent':sum(not r['derived'] for r in rows),'failures':len(failures),'manifest':str(OUT/'manifest.json')}))

if __name__=='__main__':build()
