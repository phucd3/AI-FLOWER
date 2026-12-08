"""Offline import of verified public image vectors; caller owns the transaction.

Use only under the migration owner's reviewed release operation, after encrypted
backup/restore and current image SHA checks. There is deliberately no HTTP route,
runtime write grant, filesystem read, network call, model load or implicit commit.
"""
from app.services import image_vector_store as store


def import_public_image_vectors(db, *, actor, manifest):
    if not isinstance(manifest, dict) or set(manifest) != {'model', 'results'}:
        raise ValueError('Explicit offline image manifest required')
    descriptor = manifest['model']
    if not isinstance(descriptor, dict) or set(descriptor) != {
        'model_id', 'model_revision', 'weights_sha256', 'preprocessing_version',
    }:
        raise ValueError('Complete image model namespace required')
    store._namespace(**descriptor)
    rows = manifest['results']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
        raise ValueError('Bounded public image index required')
    seen = set()
    # Nested transaction prevents a partially imported batch if a later catalog
    # fingerprint or persistent Admin check fails. Caller may still roll it back.
    with db.begin_nested():
        for row in rows:
            if not isinstance(row, dict) or set(row) != {
                'id', 'image_url', 'image_sha256', 'catalog_fingerprint', 'vector',
            }:
                raise ValueError('Unexpected image index fields')
            identity = (row['id'], row['image_sha256'])
            if identity in seen:
                raise ValueError('Duplicate image index entry')
            seen.add(identity)
            store.upsert_catalog_image_embedding(
                db, actor=actor, product_id=row['id'], image_url=row['image_url'],
                image_sha256=row['image_sha256'], catalog_fingerprint=row['catalog_fingerprint'],
                vector=row['vector'], **descriptor,
            )
    return len(rows)
