"""First-only frozen transformed-photo evaluation; no fitting or app writes."""
import argparse
from collections import Counter
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import site
import sys
import time

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'backend'))
# The cached ONNX venv and base interpreter share the exact Python ABI. Reuse
# installed application dependencies without installs, mocks or environment edits.
cached_dependencies = Path(sys.base_prefix)/'Lib/site-packages'
if cached_dependencies.is_dir():
    sys.path.append(str(cached_dependencies))
cached_user_dependencies = Path(site.getusersitepackages())
if cached_user_dependencies.is_dir():
    sys.path.append(str(cached_user_dependencies))
for key, value in dict(APP_ENV='test', DATABASE_URL='sqlite:///:memory:', JWT_SECRET=secrets.token_hex(32),
                       DELIVERY_OTP_SECRET=secrets.token_hex(32), DELIVERY_OTP_LEGACY_SECRET=secrets.token_hex(32)).items():
    os.environ[key] = value
from app.services.image_domain_service import decision_from_scores, _vector
from app.services.image_match_policy import accept_candidates, policy as matching_policy
from app.services.image_vector_store import WEIGHTS_SHA256, MODEL_REVISION


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def memory():
    try:
        import psutil
        info = psutil.Process().memory_info()
        return dict(rss_bytes=info.rss, peak_working_set_bytes=getattr(info, 'peak_wset', None))
    except ImportError:
        return dict(unavailable='psutil not installed; no estimate substituted')


def stats(values):
    return dict(n=len(values), p50_ms=float(np.median(values)), p95_ms=float(np.percentile(values, 95)),
                min_ms=min(values), max_ms=max(values)) if values else None


def main(manifest_path, selection_path, prototypes_path, model_path, out):
    assert not out.exists(), 'Refuse overwrite/retry in an existing evaluation directory'
    out.mkdir(parents=True)
    source_paths = [Path(__file__), manifest_path, selection_path, prototypes_path, model_path,
                    ROOT/'backend/app/services/image_match_policy.py', ROOT/'backend/app/services/image_match_policy.json',
                    ROOT/'backend/app/services/image_domain_service.py', ROOT/'backend/app/services/image_vector_store.py']
    before = {str(path): digest(path) for path in source_paths}
    report = dict(status='FAIL_RUNTIME', recorded_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  scope='Transformed source-photo identity ONLY, not natural new-view/commercial product/taxonomy certification',
                  source_before=before, observations=[], memory_before=memory(),
                  runtime=dict(python=sys.version, executable=sys.executable, numpy=np.__version__,
                               onnxruntime=ort.__version__, providers=['CPUExecutionProvider'],
                               cached_base_dependencies=str(cached_dependencies),
                               cached_user_dependencies=str(cached_user_dependencies)))
    references, results = [], []
    started = time.perf_counter()
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf8'))
        selection = json.loads(selection_path.read_text(encoding='utf8'))
        prototypes = json.loads(prototypes_path.read_text(encoding='utf8'))
        assert manifest['status'] == 'FROZEN_TRANSFORMED_IDENTITY_PROXY'
        assert selection['state'] == 'FROZEN_FOR_FIRST_FRESH_HOLDOUT'
        assert digest(prototypes_path) == selection['prototype_sha256']
        assert digest(model_path) == WEIGHTS_SHA256 == prototypes['image_weights_sha256']
        assert prototypes['dimensions'] == 768 and prototypes['shared_output'] == 'pooler_output'
        assert prototypes['model_revision'] == MODEL_REVISION
        assert len(manifest['references']) == 20 and len(manifest['queries']) == 80
        assert len({r['source_group'] for r in manifest['references']}) == 20
        for row in prototypes['prototypes']:
            _vector(row['vector'])
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        init = time.perf_counter()
        session = ort.InferenceSession(str(model_path), sess_options=options, providers=['CPUExecutionProvider'])
        report['session_init_ms'] = (time.perf_counter()-init)*1000
        report['memory_after_session'] = memory()
        report['domain_policy'] = selection['policy']
        report['unchanged_matching_policy'] = matching_policy()

        def embed(path, expected):
            start = time.perf_counter()
            assert digest(path) == expected, 'Image bytes drifted from frozen labels'
            with Image.open(path) as image:
                source = np.asarray(ImageOps.exif_transpose(image).convert('RGBA'), dtype=np.float32)
            source = source[:, :, :3]*(source[:, :, 3:4]/255)+255-source[:, :, 3:4]
            h, w = source.shape[:2]
            xs = np.clip((np.arange(224)+.5)*w/224-.5, 0, w-1)
            ys = np.clip((np.arange(224)+.5)*h/224-.5, 0, h-1)
            x0, y0 = xs.astype(int), ys.astype(int)
            x1, y1 = np.minimum(x0+1, w-1), np.minimum(y0+1, h-1)
            dx, dy = (xs-x0)[None, :, None], (ys-y0)[:, None, None]
            top = source[y0[:, None], x0[None, :]]*(1-dx)+source[y0[:, None], x1[None, :]]*dx
            bottom = source[y1[:, None], x0[None, :]]*(1-dx)+source[y1[:, None], x1[None, :]]*dx
            pixels = ((top*(1-dy)+bottom*dy)/127.5-1).astype(np.float32).transpose(2, 0, 1)[None, ...]
            infer = time.perf_counter()
            vector = session.run(['pooler_output'], {'pixel_values': pixels})[0].reshape(-1)
            infer_ms = (time.perf_counter()-infer)*1000
            vector = (vector/np.linalg.norm(vector)).tolist()
            _vector(vector)
            return vector, dict(embedding_total_ms=(time.perf_counter()-start)*1000, onnx_ms=infer_ms,
                                source_width=w, source_height=h)

        for index, row in enumerate(manifest['references']):
            vector, timing = embed(Path(row['path']), row['sha256'])
            # Independent synthetic offers: pure matching never rewrites or merges them.
            offers = [dict(id=2*index+1, shop_id=1, seller_id=1, sku='A-'+str(index), price=100000+index, stock=2),
                      dict(id=2*index+2, shop_id=2, seller_id=2, sku='B-'+str(index), price=120000+index, stock=7)]
            references.append(dict(source_group=row['source_group'], sha256=row['sha256'], vector=vector,
                                   offers=offers, timing=timing))
        report['reference_timing'] = stats([r['timing']['embedding_total_ms'] for r in references])
        with (out/'observations.jsonl').open('x', encoding='utf8') as progress:
            for number, query in enumerate(manifest['queries']):
                vector, timing = embed(Path(query['path']), query['sha256'])
                rank_start = time.perf_counter()
                domain_scores = {name: -1. for name in ['IN_DOMAIN', 'OUT_OF_DOMAIN']}
                for proto in prototypes['prototypes']:
                    value = math.fsum(a*b for a, b in zip(vector, proto['vector']))
                    domain_scores[proto['domain']] = max(domain_scores[proto['domain']], value)
                decision = decision_from_scores(domain_scores['IN_DOMAIN'], domain_scores['OUT_OF_DOMAIN'], selection['policy'])
                scored = sorted([(ref, math.fsum(a*b for a, b in zip(vector, ref['vector']))) for ref in references],
                                key=lambda pair: (-pair[1], pair[0]['sha256']))
                expected = next(ref for ref in references if ref['source_group'] == query['relevant_source_group'])
                candidates = [(offer['id'], score, ref['sha256']) for ref, score in scored for offer in ref['offers']]
                matched = accept_candidates(candidates, image_sha256=query['sha256'], limit=6) if decision.status == 'IN_DOMAIN' else None
                ids = [pid for pid, score in matched.matches] if matched else []
                relevant = [offer['id'] for offer in expected['offers']]
                result = dict(id=query['id'], transform=query['transform'], domain_status=decision.status,
                              domain_scores=domain_scores, ranking_status=matched.status if matched else 'NOT_RUN_DOMAIN_REJECTED',
                              ranking_reason=matched.reason if matched else decision.reason,
                              expected_ids=relevant, returned_ids=ids, raw_top1_source_group=scored[0][0]['source_group'],
                              raw_top1_correct=scored[0][0]['source_group'] == query['relevant_source_group'],
                              pipeline_top1_correct=bool(ids) and ids[0] in relevant,
                              both_independent_shop_offers_preserved=ids == relevant if ids and ids[0] in relevant else None,
                              top_similarity=scored[0][1], second_family_similarity=scored[1][1],
                              ranking_and_domain_ms=(time.perf_counter()-rank_start)*1000, **timing)
                results.append(result)
                progress.write(json.dumps(result)+'\n')
                progress.flush()
                if (number+1) % 10 == 0:
                    print(json.dumps(dict(processed=number+1, total=80)), flush=True)
        returned = [r for r in results if r['returned_ids']]
        cards = sum(len(r['returned_ids']) for r in results)
        correct_cards = sum(sum(pid in r['expected_ids'] for pid in r['returned_ids']) for r in results)
        metrics = dict(queries=80, reference_families=20, synthetic_shop_offers=40,
                       raw_top1_correct=sum(r['raw_top1_correct'] for r in results),
                       raw_top1_accuracy=sum(r['raw_top1_correct'] for r in results)/80,
                       pipeline_top1_correct=sum(r['pipeline_top1_correct'] for r in results),
                       pipeline_top1_accuracy_including_abstentions=sum(r['pipeline_top1_correct'] for r in results)/80,
                       accepted_queries=len(returned), coverage=len(returned)/80,
                       precision_at_returned_k=correct_cards/cards if cards else None, returned_cards=cards,
                       correct_returned_cards=correct_cards, wrong_family_accepted_queries=sum(bool(r['returned_ids']) and not r['pipeline_top1_correct'] for r in results),
                       domain_rejections=dict(Counter(r['domain_status'] for r in results if r['domain_status'] != 'IN_DOMAIN')),
                       ranking_status_counts=dict(Counter(r['ranking_status'] for r in results)),
                       domain_ood_false_acceptance_rate='NOT_APPLICABLE: these80 queries are positive source-photo transforms, no OOD negatives',
                       accepted_correct_queries_preserving_both_offers=sum(r['both_independent_shop_offers_preserved'] is True for r in results))
        report.update(status='COMPLETED_FIRST_EVALUATION', metrics=metrics,
                      reference_offers=[{key: value for key, value in ref.items() if key != 'vector'} for ref in references],
                      observations=results, embedding_query_timing=stats([r['embedding_total_ms'] for r in results]),
                      onnx_query_timing=stats([r['onnx_ms'] for r in results]),
                      ranking_domain_timing=stats([r['ranking_and_domain_ms'] for r in results]),
                      pipeline_query_timing=stats([r['embedding_total_ms']+r['ranking_and_domain_ms'] for r in results]))
    except Exception as error:
        report.update(error_class=type(error).__name__, error=str(error), observations=results)
    finally:
        report.update(wall_seconds=time.perf_counter()-started, memory_end=memory(),
                      source_after={str(path): digest(path) for path in source_paths},
                      limits=['Pure existing family matcher exercised with synthetic offers, no PostgreSQL/API/browser or metadata/business eligibility checks',
                              'No natural new-view/species/color/product-commercial accuracy claim; no OOD rate inferred from positive-only proxy',
                              'Two Shop offers remain separate metadata objects; no persistent commerce record or financial writer exercised',
                              'Memory is this Python/native CPU ONNX process RSS/Windows peak working set; not server/browser/WASM memory',
                              'CPU contention from concurrent tasks and warm local model-file cache may affect latency; no paid provider or deployment'])
        report['source_unchanged_during_run'] = report['source_before'] == report['source_after']
        if not report['source_unchanged_during_run']:
            report['status'] = 'SOURCE_DRIFT_NOT_QUALIFIED'
        with (out/'first-evaluation.json').open('x', encoding='utf8') as handle:
            json.dump(report, handle, indent=2)
        print(json.dumps(dict(directory=str(out), status=report['status'], metrics=report.get('metrics'))), flush=True)
    return 0 if report['status'] == 'COMPLETED_FIRST_EVALUATION' else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--selection', type=Path, required=True)
    parser.add_argument('--prototypes', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    assert args.out.resolve().is_relative_to((ROOT/'output/marketplace-upgrade').resolve())
    raise SystemExit(main(args.manifest.resolve(), args.selection.resolve(), args.prototypes.resolve(), args.model.resolve(), args.out.resolve()))
