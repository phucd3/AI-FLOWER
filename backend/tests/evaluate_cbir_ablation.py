"""Diagnostic ablation on frozen regression material. No fitting or promotion."""
import argparse
import hashlib
import json
import os
import secrets
import site
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.extend((str(ROOT / 'backend'), site.getusersitepackages()))
os.environ.update(APP_ENV='test', DATABASE_URL='sqlite:///:memory:')
for key in ('JWT_SECRET', 'DELIVERY_OTP_SECRET', 'DELIVERY_OTP_LEGACY_SECRET'):
    os.environ[key] = secrets.token_hex(32)

from app.services.image_domain_service import decision_from_scores
from app.services.image_match_policy import accept_candidates
from app.services.image_vector_store import WEIGHTS_SHA256


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def center_crop(image):
    width, height = image.size
    return image.crop((round(width*.1), round(height*.1), round(width*.9), round(height*.9)))


def preprocess(image):
    image = image.convert('RGBA')
    source = np.asarray(image, dtype=np.float32)
    source = source[:, :, :3]*(source[:, :, 3:4]/255)+255-source[:, :, 3:4]
    height, width = source.shape[:2]
    xs = np.clip((np.arange(224)+.5)*width/224-.5, 0, width-1)
    ys = np.clip((np.arange(224)+.5)*height/224-.5, 0, height-1)
    x0, y0 = xs.astype(int), ys.astype(int)
    x1, y1 = np.minimum(x0+1,width-1), np.minimum(y0+1,height-1)
    dx, dy = (xs-x0)[None,:,None], (ys-y0)[:,None,None]
    top = source[y0[:,None],x0[None,:]]*(1-dx) + source[y0[:,None],x1[None,:]]*dx
    bottom = source[y1[:,None],x0[None,:]]*(1-dx) + source[y1[:,None],x1[None,:]]*dx
    return ((top*(1-dy)+bottom*dy)/127.5-1).astype(np.float32).transpose(2,0,1)[None,...]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    base = ROOT / 'output/marketplace-upgrade'
    manifest_path = base / 'domain-fresh-20261217T0414/retrieval-identity-proxy/manifest.json'
    selection_path = base / 'domain-optimization/selection-final.json'
    v2_path = base / 'domain-optimization/prototypes-candidate.json'
    service = ROOT / 'backend/app/services'
    v1_path = service / 'image_domain_prototypes.json'
    v1_policy = service / 'image_domain_policy.json'
    manifest = read(manifest_path)
    assert digest(args.model) == WEIGHTS_SHA256
    assert digest(v2_path) == read(selection_path)['prototype_sha256']
    corpora = { 'v1': (read(v1_path), read(v1_policy)), 'v2': (read(v2_path), read(selection_path)['policy']) }
    matrices = {version: ({label: np.asarray([row['vector'] for row in pack['prototypes'] if row['domain']==label])
                           for label in ('IN_DOMAIN','OUT_OF_DOMAIN')}, policy)
                for version, (pack,policy) in corpora.items()}
    runtime = ort.SessionOptions()
    runtime.intra_op_num_threads = 2
    runtime.inter_op_num_threads = 1
    session = ort.InferenceSession(str(args.model), sess_options=runtime, providers=['CPUExecutionProvider'])

    def embed(image):
        vector = session.run(['pooler_output'], {'pixel_values': preprocess(image)})[0].reshape(-1)
        return vector / np.linalg.norm(vector)

    def domain(vector, version):
        prototypes, policy = matrices[version]
        return decision_from_scores(float((prototypes['IN_DOMAIN'] @ vector).max()),
                                    float((prototypes['OUT_OF_DOMAIN'] @ vector).max()), policy).status

    def verified_image(record):
        path = Path(record['path'])
        assert digest(path) == record['sha256']
        with Image.open(path) as image:
            return ImageOps.exif_transpose(image).convert('RGB')

    references = manifest['references']
    photos = [verified_image(row) for row in references]
    full = np.asarray([embed(image) for image in photos])
    cropped = np.asarray([embed(center_crop(image)) for image in photos])
    configurations = {
        'active_v1_full': ('v1', False, False, True),
        'offline_v2_full': ('v2', False, False, True),
        'retrieval_without_domain_diagnostic': ('v2', False, False, False),
        'v2_query_crop_retrieval': ('v2', True, False, True),
        'v2_multi_view_reference': ('v2', False, True, True),
        'v2_query_crop_and_multi_view_reference': ('v2', True, True, True),
    }
    results = {key: [] for key in configurations}
    for query in manifest['queries']:
        start = time.perf_counter()
        image = verified_image(query)
        original = embed(image)
        original_ms = (time.perf_counter()-start)*1000
        start_crop = time.perf_counter()
        crop = embed(center_crop(image))
        crop_ms = (time.perf_counter()-start_crop)*1000
        expected = next(i for i,row in enumerate(references) if row['source_group']==query['relevant_source_group'])
        domains = {version: domain(original, version) for version in corpora}
        for name, (version, query_crop, multi_reference, domain_gate) in configurations.items():
            rank_time = time.perf_counter()
            # Keep domain evidence on the full selected image. Match views only
            # affect reference ranking, so this isolates the retrieval ablation.
            vector = crop if query_crop else original
            scores = full @ vector
            if multi_reference:
                scores = np.maximum(scores, cropped @ vector)
            order = sorted(range(len(references)), key=lambda i: (-scores[i], references[i]['sha256']))
            raw_rank = order.index(expected)+1
            rank_input = [(2*i+j, float(scores[i]), row['sha256'])
                          for i,row in enumerate(references) for j in (1,2)]
            decision = accept_candidates(rank_input, image_sha256=query['sha256']) if domains[version]=='IN_DOMAIN' or not domain_gate else None
            returned = [pid for pid,_ in decision.matches] if decision else []
            relevant = {2*expected+1,2*expected+2}
            results[name].append(dict(id=query['id'], transform=query['transform'], raw_family_rank=raw_rank,
                domain=domains[version], response=decision.status if decision else 'DOMAIN_REJECTED',
                reason=decision.reason if decision else 'domain_rejected', returned=len(returned),
                relevant_returned=sum(pid in relevant for pid in returned), wrong_family=bool(returned) and returned[0] not in relevant,
                correct_top1=bool(returned) and returned[0] in relevant,
                latency_ms=original_ms+(crop_ms if query_crop else 0)+(time.perf_counter()-rank_time)*1000))
    summaries = {}
    for name, rows in results.items():
        count = len(rows)
        returned = sum(row['returned'] for row in rows)
        correct = sum(row['correct_top1'] for row in rows)
        relevant = sum(row['relevant_returned'] for row in rows)
        summaries[name] = dict(queries=count,
            raw_family_recall_at_k={k:sum(r['raw_family_rank']<=k for r in rows)/count for k in (1,5,10)},
            raw_family_mrr=sum(1/r['raw_family_rank'] for r in rows)/count,
            pipeline_top1=correct/count, pipeline_mrr=correct/count, pipeline_frr=1-correct/count,
            coverage=sum(bool(r['returned']) for r in rows)/count,
            returned_precision=relevant/returned if returned else None,
            precision_at_k={k:sum(min(k,r['relevant_returned']) for r in rows)/(count*k) for k in (1,5,10)},
            wrong_family_accepts=sum(r['wrong_family'] for r in rows),
            median_image_and_rank_ms=statistics.median(r['latency_ms'] for r in rows))
    args.out.mkdir(exist_ok=False)
    report = dict(status='OFFLINE_REGRESSION_ONLY', summaries=summaries, observations=results,
        inputs={str(p):digest(p) for p in (manifest_path,selection_path,v2_path,v1_path,v1_policy,args.model,service/'image_match_policy.json')},
        limits=['Previously evaluated 80 transformed positives, not fresh qualification.',
                'Single original photo and derived reference crop, not independently photographed angles.',
                'No authoritative metadata, object detection, real species labels, or eligible commerce fixtures in this proxy.',
                'The reference matcher admits one family; pipeline MRR equals correct Top-1 rate.',
                'Precision@K counts missing slots as misses. Returned precision uses returned cards only.',
                'Rejection bypass is a diagnostic upper bound only. OOD acceptance comes from the separate 105 negative domain set.'])
    (args.out/'ablation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps(summaries), flush=True)


if __name__ == '__main__':
    main()
