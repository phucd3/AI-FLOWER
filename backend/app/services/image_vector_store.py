"""768-D local image retrieval, isolated from 1536-D Gemini text embeddings.

The server pins the descriptor. Customer vectors are transient query parameters;
only reviewed public catalog images may be indexed by an offline Admin using a
migration-owner connection. This module never fetches a URL, loads a model,
creates schema, commits, or writes an order/financial record.

The URL-list fingerprint invalidates vectors whenever cover/gallery/variant
images change. Normal uploads are immutable content-addressed files. Legacy
32-hex files overwritten out of band at the same URL need explicit reindexing;
detecting that exceptional case belongs to the offline media manifest check.
"""
from dataclasses import dataclass
import math
import re

from fastapi import HTTPException
from sqlalchemy import bindparam, select, text

from app.models import User


DIMENSIONS = 768
MODEL_ID = 'onnx-community/siglip2-base-patch16-224-ONNX'
MODEL_REVISION = 'dedd1e35000301332db9d8d769b3c0f9d5af72ad'
WEIGHTS_SHA256 = '03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa'
PREPROCESSING_VERSION = 'siglip2-rgb-bilinear224-mean05-std05-v1'

# One expression is shared by indexing and ranking, including active variant
# images in ID order. PostgreSQL built-in sha256 needs no pgcrypto extension.
_IMAGE_SNAPSHOT = """jsonb_build_object(
 'cover',p.image_url,'gallery',COALESCE(NULLIF(p.image_urls::jsonb,'null'::jsonb),'[]'::jsonb),
 'variants',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',v.id,'images',v.image_urls::jsonb) ORDER BY v.id)
                     FROM public.product_variants v WHERE v.product_id=p.id AND v.is_active), '[]'::jsonb))"""
_FINGERPRINT = "encode(sha256(convert_to((" + _IMAGE_SNAPSHOT + ")::text,'UTF8')),'hex')"
_PUBLIC_SCOPE = """p.status='ACTIVE' AND s.status='ACTIVE' AND EXISTS (
 SELECT 1 FROM public.product_variants priced WHERE priced.product_id=p.id
 AND priced.is_active AND priced.price>0 AND priced.price<1000000000000000)"""


def _namespace(model_id, model_revision, weights_sha256, preprocessing_version):
    if (model_id, model_revision, weights_sha256, preprocessing_version) != (
        MODEL_ID, MODEL_REVISION, WEIGHTS_SHA256, PREPROCESSING_VERSION,
    ):
        raise ValueError('Unreviewed image model namespace')
    return dict(model_id=model_id, model_revision=model_revision,
                weights_sha256=weights_sha256, preprocessing_version=preprocessing_version)


def _vector(vector):
    if not isinstance(vector, (list, tuple)) or len(vector) != DIMENSIONS:
        raise ValueError('Image vector must have 768 dimensions')
    if any(type(value) not in (int, float) or abs(value) > 1.001 or not math.isfinite(value) for value in vector):
        raise ValueError('Image vector must contain finite numbers')
    if abs(math.sqrt(math.fsum(value * value for value in vector)) - 1) > 0.001:
        raise ValueError('Image vector must have unit norm')
    return '[' + ','.join(format(float(value), '.9g') for value in vector) + ']'


def _ids(values):
    if not isinstance(values, (list, tuple, set)) or len(values) > 5000:
        raise ValueError('Eligible product IDs must be bounded')
    if any(type(value) is not int or not 0 < value < 2**31 for value in values):
        raise ValueError('Invalid eligible product ID')
    return sorted(set(values))


@dataclass(frozen=True)
class CatalogImageSnapshot:
    product_id: int
    fingerprint: str
    image_urls: tuple[str, ...]


def catalog_image_snapshots(db, product_ids):
    """Offline public metadata only; an empty or ineligible set yields no rows."""
    ids = _ids(product_ids)
    if not ids:
        return {}
    rows = db.execute(text(f"""SELECT p.id, {_IMAGE_SNAPSHOT} AS snapshot, {_FINGERPRINT} AS fingerprint
        FROM public.products p JOIN public.shops s ON s.id=p.shop_id
        WHERE p.id IN :ids AND {_PUBLIC_SCOPE}""").bindparams(bindparam('ids', expanding=True)), {'ids': ids})
    result = {}
    for pid, snapshot, fingerprint in rows:
        urls = [snapshot['cover'], *snapshot['gallery']]
        urls += [url for variant in snapshot['variants'] for url in (variant['images'] or [])]
        result[pid] = CatalogImageSnapshot(pid, fingerprint, tuple(dict.fromkeys(url for url in urls if url)))
    return result


def _catalog_image_input(product_id, image_url, image_sha256, catalog_fingerprint, vector):
    literal = _vector(vector)
    _ids([product_id])
    if not isinstance(image_sha256, str) or not re.fullmatch('[0-9a-f]{64}', image_sha256):
        raise ValueError('Invalid public image SHA256')
    if not isinstance(catalog_fingerprint, str) or not re.fullmatch('[0-9a-f]{64}', catalog_fingerprint):
        raise ValueError('Invalid catalog image fingerprint')
    if not isinstance(image_url, str) or len(image_url) > 1000:
        raise ValueError('Invalid public image URL')
    # Only managed public image paths are indexable. No remote URLs, private
    # proof routes, data URLs, traversal, fragment, credentials or query strings.
    if not re.fullmatch(r'/media/(?:[0-9a-f]{32}|product-[1-9][0-9]*-[0-9a-f]{64})\.(?:jpg|png|webp)', image_url):
        raise ValueError('Only managed public catalog images can be indexed')
    embedded_hash = re.search(r'product-[1-9][0-9]*-([0-9a-f]{64})\.', image_url)
    if embedded_hash and embedded_hash[1] != image_sha256:
        raise ValueError('Immutable image filename disagrees with content SHA256')
    return literal


def _require_current_catalog_image(snapshot, image_url, catalog_fingerprint):
    if not snapshot or image_url not in snapshot.image_urls or catalog_fingerprint != snapshot.fingerprint:
        raise ValueError('Public catalog image changed or is ineligible')


def upsert_catalog_image_embedding(db, *, actor: User, product_id, image_url, image_sha256,
                                   catalog_fingerprint, vector, model_id=MODEL_ID,
                                   model_revision=MODEL_REVISION, weights_sha256=WEIGHTS_SHA256,
                                   preprocessing_version=PREPROCESSING_VERSION):
    """Offline Admin only. The runtime DB role has SELECT and cannot execute this write.

    The caller computes content SHA256 from the reviewed public image's bytes,
    not user uploads, and passes the snapshot it actually embedded. A changed
    catalog snapshot is rejected instead of indexing stale evidence.
    """
    if not isinstance(actor, User) or actor.role != 'ADMIN' or actor.status != 'ACTIVE':
        raise HTTPException(403, 'Active Admin required for offline image indexing')
    descriptor = _namespace(model_id, model_revision, weights_sha256, preprocessing_version)
    literal = _catalog_image_input(product_id, image_url, image_sha256, catalog_fingerprint, vector)
    if db.scalar(select(User.id).where(User.id == actor.id, User.role == 'ADMIN', User.status == 'ACTIVE')) is None:
        raise HTTPException(403, 'Persistent active Admin required for offline image indexing')
    snapshot = catalog_image_snapshots(db, [product_id]).get(product_id)
    _require_current_catalog_image(snapshot, image_url, catalog_fingerprint)
    # Lock the product so a normal catalog update cannot interleave with the
    # final fingerprint recheck and publication. No row is created automatically.
    row = db.execute(text(f"""SELECT {_FINGERPRINT} FROM public.products p
        WHERE p.id=:product_id FOR SHARE OF p"""), {'product_id': product_id}).scalar_one_or_none()
    if row != catalog_fingerprint:
        raise ValueError('Public catalog image changed during indexing')
    db.execute(text("""INSERT INTO public.product_image_embeddings
        (product_id,image_url,image_sha256,catalog_fingerprint,model_id,model_revision,weights_sha256,
         preprocessing_version,embedding,indexed_by,indexed_at)
        VALUES (:product_id,:image_url,:image_sha256,:catalog_fingerprint,:model_id,:model_revision,:weights_sha256,
                :preprocessing_version,CAST(:embedding AS vector),:actor_id,CURRENT_TIMESTAMP)
        ON CONFLICT (product_id,image_sha256,model_id,model_revision,weights_sha256,preprocessing_version)
        DO UPDATE SET image_url=EXCLUDED.image_url,catalog_fingerprint=EXCLUDED.catalog_fingerprint,
          embedding=EXCLUDED.embedding,indexed_by=EXCLUDED.indexed_by,indexed_at=CURRENT_TIMESTAMP"""), {
            **descriptor, 'product_id': product_id, 'image_url': image_url, 'image_sha256': image_sha256,
            'catalog_fingerprint': catalog_fingerprint, 'embedding': literal, 'actor_id': actor.id,
        })
    return True


def image_index_status(db):
    """Read-only readiness for the pinned namespace; no schema creation fallback."""
    if not db.scalar(text("SELECT to_regclass('public.product_image_embeddings') IS NOT NULL")):
        return {'ready': False, 'product_count': 0}
    rows = db.scalar(text(f"""SELECT count(DISTINCT e.product_id)
        FROM public.product_image_embeddings e JOIN public.products p ON p.id=e.product_id
        JOIN public.shops s ON s.id=p.shop_id WHERE {_PUBLIC_SCOPE}
          AND e.model_id=:model_id AND e.model_revision=:model_revision AND e.weights_sha256=:weights_sha256
          AND e.preprocessing_version=:preprocessing_version AND e.catalog_fingerprint={_FINGERPRINT}"""),
        _namespace(MODEL_ID, MODEL_REVISION, WEIGHTS_SHA256, PREPROCESSING_VERSION))
    return {'ready': bool(rows), 'product_count': int(rows)}


def _image_candidate_rows(db, vector, eligible_ids, *, model_id=MODEL_ID,
                          model_revision=MODEL_REVISION, weights_sha256=WEIGHTS_SHA256,
                          preprocessing_version=PREPROCESSING_VERSION, limit=6, include_metadata=False):
    descriptor = _namespace(model_id, model_revision, weights_sha256, preprocessing_version)
    literal = _vector(vector)
    ids = _ids(eligible_ids)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('Image ranking limit must be between 1 and 20')
    if not ids:
        return []
    rows = db.execute(text(f"""WITH universe AS (SELECT e.product_id,e.image_sha256,e.embedding,p.flower_type,p.color,p.material_type,c.name AS category
        FROM public.product_image_embeddings e
        JOIN public.products p ON p.id=e.product_id JOIN public.shops s ON s.id=p.shop_id
        LEFT JOIN public.categories c ON c.id=p.category_id
        WHERE {_PUBLIC_SCOPE}
          AND e.model_id=:model_id AND e.model_revision=:model_revision AND e.weights_sha256=:weights_sha256
          AND e.preprocessing_version=:preprocessing_version AND e.catalog_fingerprint={_FINGERPRINT}),
        scored AS (SELECT e.product_id, e.image_sha256,
         max(1-(e.embedding <=> CAST(:embedding AS vector))) AS similarity
        FROM universe e WHERE e.product_id IN :ids
        GROUP BY e.product_id,e.image_sha256),
        families AS (SELECT image_sha256, row_number() OVER
            (ORDER BY max(similarity) DESC,image_sha256) AS family_rank
            FROM scored GROUP BY image_sha256),
        metadata AS (SELECT image_sha256,jsonb_agg(DISTINCT jsonb_build_object(
            'flower_type',flower_type,'color',color,'category',category,'material_type',material_type)) AS declarations
            FROM universe WHERE image_sha256 IN (SELECT image_sha256 FROM families WHERE family_rank<=2) GROUP BY image_sha256),
        numbered AS (SELECT scored.*,row_number() OVER
            (PARTITION BY image_sha256 ORDER BY similarity DESC,product_id) AS within_family
            FROM scored)
        SELECT n.product_id,n.image_sha256,n.similarity,CASE WHEN n.within_family=1 THEN m.declarations ELSE NULL END AS declarations FROM numbered n
        JOIN metadata m ON m.image_sha256=n.image_sha256
        JOIN families f ON f.image_sha256=n.image_sha256
        WHERE f.family_rank<=2 AND n.within_family<=:limit
        ORDER BY f.family_rank,n.similarity DESC,n.product_id
        """).bindparams(bindparam('ids', expanding=True)), {
            **descriptor, 'embedding': literal, 'ids': ids, 'limit': limit,
        })
    return [(int(row.product_id), max(-1.0, min(1.0, float(row.similarity))),row.image_sha256,
             row.declarations) if include_metadata else
            (int(row.product_id),max(-1.0,min(1.0,float(row.similarity))),row.image_sha256) for row in rows]


def match_image_candidates(db, vector, eligible_ids, *, image_sha256=None, limit=6, **descriptor):
    from app.services.image_match_policy import accept_candidates,image_family_metadata_reason,ImageMatchDecision
    # Inspect competing image families even when the caller only needs one card.
    # This bounded pool is ranking input, never a promise to return twenty items.
    if type(limit) is not int or not 1<=limit<=20:
        raise ValueError('Image ranking limit must be between 1 and 20')
    rows=_image_candidate_rows(db,vector,eligible_ids,limit=20,include_metadata=True,**descriptor)
    decision=accept_candidates([row[:3] for row in rows],image_sha256=image_sha256,limit=limit)
    if decision.matches:
        winner=min(rows,key=lambda row:(-row[1],row[2]))
        conflict=image_family_metadata_reason(winner[3])
        if conflict:return ImageMatchDecision('AMBIGUOUS',(),conflict)
    return decision


def rank_image_candidates(db, vector, eligible_ids, *, limit=6, **descriptor):
    return list(match_image_candidates(db,vector,eligible_ids,limit=limit,**descriptor).matches)
