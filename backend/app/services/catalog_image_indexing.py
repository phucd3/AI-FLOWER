"""Offline import of verified public image vectors; caller owns the transaction.

Use only under the migration owner's reviewed release operation, after encrypted
backup/restore and current image SHA checks. There is deliberately no HTTP route,
runtime write grant, filesystem read, network call, model load or implicit commit.
"""
from app.services import image_vector_store as store


def _manifest_rows(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {'model', 'results'}:
        raise ValueError('Explicit offline image manifest required')
    descriptor = manifest['model']
    if not isinstance(descriptor, dict) or set(descriptor) != {
        'model_id', 'model_revision', 'weights_sha256', 'preprocessing_version',
    }:
        raise ValueError('Complete image model namespace required')
    descriptor = store._namespace(**descriptor)
    rows = manifest['results']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
        raise ValueError('Bounded public image index required')
    return descriptor, rows


def _row_identity(row):
    if not isinstance(row, dict) or set(row) != {
        'id', 'image_url', 'image_sha256', 'catalog_fingerprint', 'vector',
    }:
        raise ValueError('Unexpected image index fields')
    if type(row['id']) is not int or not isinstance(row['image_sha256'], str):
        raise ValueError('Invalid public image index identity')
    return (row['id'], row['image_sha256'])


def preflight_public_image_vectors(db, *, manifest, verified_image_hashes):
    """Check a batch through a read-only catalog snapshot before the approved import.

    verified_image_hashes must come from an independent SHA-256 pass over the
    reviewed public media bytes. This function reads catalog metadata only, so
    it cannot attest media custody, grant write authority, or reserve a snapshot.
    """
    _, rows = _manifest_rows(manifest)
    if not isinstance(verified_image_hashes, dict) or len(verified_image_hashes) > len(rows):
        raise ValueError('Expected verified public media hashes by URL')
    seen = set()
    urls = set()
    for row in rows:
        identity = _row_identity(row)
        if identity in seen:
            raise ValueError('Duplicate image index entry')
        seen.add(identity)
        store._catalog_image_input(row['id'], row['image_url'], row['image_sha256'],
                                   row['catalog_fingerprint'], row['vector'])
        if verified_image_hashes.get(row['image_url']) != row['image_sha256']:
            raise ValueError('Reviewed public media hash missing or changed')
        urls.add(row['image_url'])
    if urls != verified_image_hashes.keys():
        raise ValueError('Verified public media URLs differ from the index manifest')
    product_ids = {row['id'] for row in rows}
    snapshots = store.catalog_image_snapshots(db, product_ids)
    for row in rows:
        store._require_current_catalog_image(snapshots.get(row['id']), row['image_url'], row['catalog_fingerprint'])
    return {'image_count': len(rows), 'product_count': len(product_ids)}


def import_public_image_vectors(db, *, actor, manifest):
    descriptor, rows = _manifest_rows(manifest)
    seen = set()
    # Nested transaction prevents a partially imported batch if a later catalog
    # fingerprint or persistent Admin check fails. Caller may still roll it back.
    with db.begin_nested():
        for row in rows:
            identity = _row_identity(row)
            if identity in seen:
                raise ValueError('Duplicate image index entry')
            seen.add(identity)
            store.upsert_catalog_image_embedding(
                db, actor=actor, product_id=row['id'], image_url=row['image_url'],
                image_sha256=row['image_sha256'], catalog_fingerprint=row['catalog_fingerprint'],
                vector=row['vector'], **descriptor,
            )
    return len(rows)
