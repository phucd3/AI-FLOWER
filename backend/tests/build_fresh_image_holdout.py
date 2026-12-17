"""Fresh licensed domain data; no model, inference, tuning or score-based labels.

The output is provisional until explicit contact-sheet review and label freeze.
All variants inherit the original split. Unselected downloads are retained.
"""
import argparse
import concurrent.futures
import csv
import datetime
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

from PIL import Image, ImageDraw, ImageEnhance, ImageOps

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / 'output/marketplace-upgrade/image-domain'
CLASSES = ['Motorcycle', 'Car', 'Computer monitor', 'Mobile phone', 'Person', 'Cat', 'Dog', 'Food', 'Book']


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def dhash(path):
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert('L').resize((9, 8))
        values = list((getattr(image, 'get_flattened_data', None) or image.getdata)())
    return sum((values[y*9+x] > values[y*9+x+1]) << (y*8+x) for y in range(8) for x in range(8))


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    images = out / 'images'
    images.mkdir()
    manifests = [OLD/'manifest.json', OLD/'quality-holdout/manifest.json']
    oldrows = []
    for path in manifests:
        value = json.loads(path.read_text(encoding='utf8'))
        oldrows += value.get('rows', value.get('cases', [])) if isinstance(value, dict) else value
    oldgroups = {row.get('source_group') for row in oldrows}
    oldsha = {row['sha256'] for row in oldrows}
    oldhash = []
    for row in oldrows:
        path = Path(row['path'])
        path = path if path.is_absolute() else OLD/path
        if path.is_file():
            oldhash.append(dhash(path))
    acceptedhash, rows, exclusions, failures = [], [], [], []

    def add(path, group, domain, category, source, author, license_, split, derived=False):
        digest, visual = sha(path.read_bytes()), dhash(path)
        if not derived and (group in oldgroups or digest in oldsha or any((visual ^ old).bit_count() <= 8 for old in oldhash + acceptedhash)):
            exclusions.append(dict(source_group=group, sha256=digest, reason='Old source/SHA or old/new independent dHash<=8'))
            return False
        if not derived:
            acceptedhash.append(visual)
        rows.append(dict(id=path.stem, path=str(path.resolve()), source_group=group, leakage_group=sha(group.encode()),
                         expected_domain=domain, category=category, sha256=digest, dhash=hex(visual), source_url=source,
                         author=author, license=license_, derived=derived, split=split, review_status='PENDING_VISUAL_REVIEW'))
        return True

    with tarfile.open(OLD/'flowers.tgz') as archive:
        license_ = archive.extractfile('flower_photos/LICENSE.txt').read().decode()
        (out/'tensorflow-LICENSE.txt').write_text(license_, encoding='utf8')
        for category in ['daisy', 'dandelion', 'roses', 'sunflowers', 'tulips']:
            count = 0
            members = [m for m in archive.getmembers() if m.name.startswith('flower_photos/'+category+'/') and m.name.endswith('.jpg')]
            for member in sorted(members, key=lambda m: sha(('fresh-v1:'+m.name).encode())):
                if 'tf:'+member.name in oldgroups:
                    continue
                path = images/('tf-'+category+'-'+Path(member.name).name)
                path.write_bytes(archive.extractfile(member).read())
                credit = next((line for line in license_.splitlines() if Path(member.name).name in line), '')
                assert credit, 'Missing per-image attribution'
                if add(path, 'tf:'+member.name, 'IN_DOMAIN', category, 'https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz', credit, 'CC BY 2.0; tensorflow-LICENSE.txt', 'holdout' if count < 24 else 'validation'):
                    count += 1
                if count == 32:
                    break

    names = dict(csv.reader((OLD/'oi-classes.csv').open(encoding='utf8')))
    labels = {}
    for row in csv.DictReader((OLD/'oi-labels.csv').open(encoding='utf8')):
        if row['Confidence'] == '1':
            labels.setdefault(row['ImageID'], set()).add(names[row['LabelName']])
    metadata = {r['ImageID']: r for r in csv.DictReader((OLD/'oi-validation-images.csv').open(encoding='utf8'))}
    jobs, used = [], set()
    for category in CLASSES + ['person-with-flowers']:
        choices = [key for key, tags in labels.items() if key not in used and 'oi:'+key not in oldgroups
                   and metadata[key]['License'] == 'https://creativecommons.org/licenses/by/2.0/'
                   and (({'Flower', 'Person'} <= tags) if category == 'person-with-flowers' else
                        category in tags and not tags.intersection({'Flower', 'Common sunflower', 'Flowerpot'}))]
        for key in sorted(choices, key=lambda key: sha(('fresh-v1:'+key).encode()))[:24]:
            used.add(key)
            jobs.append((key, category))

    def download(job):
        key, category = job
        path = images/('oi-'+key+'.jpg')
        try:
            with urllib.request.urlopen('https://s3.amazonaws.com/open-images-dataset/validation/'+key+'.jpg', timeout=40) as response:
                raw = response.read(12*1024*1024)
            with Image.open(io.BytesIO(raw)) as image:
                image.verify()
            path.write_bytes(raw)
            return key, category, path, None
        except Exception as error:
            return key, category, path, type(error).__name__

    counts = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for key, category, path, error in pool.map(download, jobs):
            if error:
                failures.append(dict(id=key, category=category, error=error))
                continue
            count = counts.get(category, 0)
            if count >= (20 if category == 'person-with-flowers' else 16):
                continue
            split = 'holdout' if count < (15 if category == 'person-with-flowers' else 12) else 'validation'
            info = metadata[key]
            if add(path, 'oi:'+key, 'IN_DOMAIN' if category == 'person-with-flowers' else 'OUT_OF_DOMAIN', category,
                   info['OriginalLandingURL'], info['Author'], info['License'], split):
                counts[category] = count + 1

    for filename in ['Fake-flowers.JPG.metadata.json', 'Artificial-flowers-rose.jpg.metadata.json']:
        page = next(iter(json.loads((OLD/filename).read_text(encoding='utf8'))['query']['pages'].values()))
        info = page['imageinfo'][0]
        path = images/('commons-'+filename.split('.')[0]+'.jpg')
        try:
            request = urllib.request.Request(info['url'].split('?')[0], headers={'User-Agent': 'AIFlowerResearch/1.0 (licensed QA dataset)'})
            with urllib.request.urlopen(request, timeout=35) as response:
                raw = response.read(12*1024*1024)
            with Image.open(io.BytesIO(raw)) as image:
                image.verify()
            path.write_bytes(raw)
            ext = info['extmetadata']
            add(path, 'commons:'+page['title'], 'IN_DOMAIN', 'artificial-flowers', info['descriptionurl'], ext['Artist']['value'], ext['LicenseShortName']['value'], 'holdout')
        except Exception as error:
            failures.append(dict(id=page['title'], scope='artificial-flowers', error=type(error).__name__))

    for index, row in enumerate([r for r in rows if r['category'] in ['roses', 'tulips', 'person-with-flowers']][:24]):
        with Image.open(row['path']) as source:
            source = ImageOps.exif_transpose(source).convert('RGB')
            w, h = source.size
            if index % 2:
                kind, changed = 'crop', source.crop((int(w*.15), int(h*.15), int(w*.85), int(h*.85)))
            else:
                kind = 'screenshot'
                changed = Image.new('RGB', (w+24, h+70), '#eeeeee')
                changed.paste(source, (12, 50))
                ImageDraw.Draw(changed).text((12, 12), 'Synthetic browser frame', fill='black')
            path = images/(row['id']+'-'+kind+'.png')
            changed.save(path)
            add(path, row['source_group'], 'IN_DOMAIN', kind, row['source_url'], row['author'], row['license'], row['split'], True)

    for start in range(0, len(rows), 40):
        page = Image.new('RGB', (1400, 1200), 'white')
        draw = ImageDraw.Draw(page)
        for k, row in enumerate(rows[start:start+40]):
            with Image.open(row['path']) as source:
                image = ImageOps.exif_transpose(source).convert('RGB')
                image.thumbnail((170, 180))
            x, y = k % 8 * 175, k // 8 * 240
            page.paste(image, (x, y))
            draw.text((x, y+184), str(start+k)+' '+row['category'][:18], fill='black')
            draw.text((x, y+201), row['split'], fill='black')
        page.save(out/('contact-'+str(start//40)+'.jpg'))
    manifest = dict(schema_version=1, status='PROVISIONAL_VISUAL_REVIEW_REQUIRED', created=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    score_access='No model imports, inference or prediction access during data preparation/review',
                    old_manifests={str(p): sha(p.read_bytes()) for p in manifests}, old_excluded_rows=len(oldrows), old_hashes_loaded=len(oldhash),
                    grouping='Old sources/SHA/dHash<=8 excluded; new independent near duplicates excluded; derivative split/source inherited',
                    rows=rows, failures=failures, exclusions=exclusions,
                    limitations=['No exact-product identity ground truth', 'Source annotations require visual review before freeze',
                                 'Derivatives are not independent photos', 'Surplus unselected downloads are not benchmark rows'])
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf8')
    print(json.dumps(dict(directory=str(out), rows=len(rows), counts=counts, failures=failures)))


def verify(out):
    """Verify frozen labels/bytes and split isolation without model access."""
    path = out/'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf8'))
    assert manifest['status'] == 'FROZEN_VISUALLY_REVIEWED'
    assert sha(path.read_bytes()) == (out/'manifest.sha256').read_text().split()[0]
    rows = manifest['rows']
    reviews = json.loads((out/'visual-reviews.json').read_text(encoding='utf8'))
    hashes = []
    for row in rows:
        assert sha(Path(row['path']).read_bytes()) == row['sha256']
        assert reviews[row['id']]['expected_domain'] == row['expected_domain']
        assert reviews[row['id']]['sha256'] == row['sha256']
        hashes.append(dhash(Path(row['path'])))
    for i, row in enumerate(rows):
        for j in range(i):
            if row['source_group'] == rows[j]['source_group'] or (hashes[i] ^ hashes[j]).bit_count() <= 8:
                assert row['split'] == rows[j]['split']
    for filename, expected in manifest['old_manifests'].items():
        assert sha(Path(filename).read_bytes()) == expected
        old = json.loads(Path(filename).read_text(encoding='utf8'))['rows']
        oldgroups = {(r.get('source_group') or '').replace('fresh-tf:', 'tf:') for r in old}
        oldsha = {r['sha256'] for r in old}
        oldhash = [dhash(Path(r['path'])) for r in old]
        for row, visual in zip(rows, hashes):
            assert row['source_group'].replace('fresh-tf:', 'tf:') not in oldgroups
            assert row['sha256'] not in oldsha
            assert all((visual ^ other).bit_count() > 8 for other in oldhash)
    return manifest


def retrieval_proxy(out):
    """Fixed image-identity proxy, NOT natural-view/product taxonomy accuracy."""
    manifest = verify(out)
    directory = out/'retrieval-identity-proxy'
    directory.mkdir(exist_ok=False)
    candidates = [r for r in manifest['rows'] if r['split'] == 'holdout'
                  and r['expected_domain'] == 'IN_DOMAIN' and not r['derived']]
    references = sorted(candidates, key=lambda r: sha(('fresh-retrieval-v1:'+r['source_group']).encode()))[:20]
    assert len({r['source_group'] for r in references}) == 20
    queries = []
    for index, reference in enumerate(references):
        with Image.open(reference['path']) as source:
            source = ImageOps.exif_transpose(source).convert('RGB')
            w, h = source.size
            resized = source.copy()
            resized.thumbnail((384, 384))
            border = max(1, round(max(w, h)*.05))
            transforms = {
                'crop5': source.crop((int(w*.05), int(h*.05), int(w*.95), int(h*.95))),
                'resize-jpeg70': resized,
                'brightness09': ImageEnhance.Brightness(source).enhance(.9),
                'white-border5': ImageOps.expand(source, border=border, fill='white'),
            }
            for kind, image in transforms.items():
                path = directory/(str(index)+'-'+kind+'.jpg')
                image.save(path, format='JPEG', quality=70 if kind == 'resize-jpeg70' else 95)
                queries.append(dict(id=path.stem, path=str(path.resolve()), sha256=sha(path.read_bytes()),
                                    relevant_source_group=reference['source_group'], reference_sha256=reference['sha256'],
                                    split='holdout', transform=kind, derived=True))
    result = dict(status='FROZEN_TRANSFORMED_IDENTITY_PROXY', created=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  source_manifest_sha256=sha((out/'manifest.json').read_bytes()), references=references, queries=queries,
                  selection='20 independent holdout source families by fixed source-group hash; four fixed transforms, no scores inspected',
                  limitations=['This is synthetic near-view source-photo identity, not natural new-view Top1/Precision@K or botanical truth',
                               'Reference photos include garden/people/multiobject scenes, not a verified commercial catalog',
                               'All offers sharing a matching family remain independent; this proxy has no merchant or financial writer'])
    path = directory/'manifest.json'
    path.write_text(json.dumps(result, indent=2)+'\n', encoding='utf8')
    (directory/'manifest.sha256').write_text(sha(path.read_bytes())+'  manifest.json\n')
    print(json.dumps(dict(proxy_manifest=str(path), sha256=sha(path.read_bytes()), references=20, queries=80)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--retrieval-proxy', action='store_true')
    args = parser.parse_args()
    output = args.out.resolve()
    assert output.is_relative_to((ROOT/'output/marketplace-upgrade').resolve()) and output.name.startswith('domain-fresh-')
    if args.retrieval_proxy:
        retrieval_proxy(output)
    elif args.verify:
        value = verify(output)
        print(json.dumps(dict(status='PASS_FROZEN_DATA_INTEGRITY', counts=value['counts'])))
    else:
        build(output)
