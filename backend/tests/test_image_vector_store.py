from datetime import date
from os import getenv
from pathlib import Path

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Order, Product, ProductVariant, Seller, Shop, User, WalletTransaction
from app.services.catalog_image_indexing import preflight_public_image_vectors
from app.services import image_vector_store as store


def unit(axis=0):
    return [float(i == axis) for i in range(768)]


class NoDatabase:
    def __getattr__(self, name):
        pytest.fail('Invalid input reached database: ' + name)


@pytest.mark.parametrize('vector', [[], [0.] * 767, [0.] * 769, [0.] * 768,
    [float('nan')] + [0.] * 767, [float('inf')] + [0.] * 767, [True] + [0.] * 767,
    ['1'] + [0.] * 767, [2.] + [0.] * 767, [10**400] + [0.] * 767, [0.5] + [0.] * 767])
def test_invalid_vectors_are_rejected_before_database(vector):
    with pytest.raises(ValueError):
        store.rank_image_candidates(NoDatabase(), vector, [1])


@pytest.mark.parametrize('field,value', [('model_id', 'openai/other'), ('model_revision', '0' * 40),
    ('weights_sha256', '0' * 64), ('preprocessing_version', 'wrong')])
def test_namespace_cannot_mix_models_or_preprocessing(field, value):
    with pytest.raises(ValueError):
        store.rank_image_candidates(NoDatabase(), unit(), [1], **{field: value})


@pytest.mark.parametrize('ids,limit', [([True], 6), (['1 OR 1=1'], 6), ([-1], 6), (list(range(5001)), 6),
                                    ([1], 0), ([1], 21), ([1], True)])
def test_bounds_and_types_are_not_coerced(ids, limit):
    with pytest.raises(ValueError):
        store.rank_image_candidates(NoDatabase(), unit(), ids, limit=limit)


def test_empty_eligible_scope_does_not_query_or_create_anything():
    assert store.rank_image_candidates(NoDatabase(), unit(), []) == []


@pytest.mark.parametrize('role,status', [('CUSTOMER', 'ACTIVE'), ('SELLER', 'ACTIVE'),
                                        ('DRIVER', 'ACTIVE'), ('ADMIN', 'SUSPENDED')])
def test_offline_index_requires_admin(role, status):
    with pytest.raises(HTTPException) as error:
        store.upsert_catalog_image_embedding(NoDatabase(), actor=User(id=1, role=role, status=status),
            product_id=1, image_url='/media/' + 'a' * 32 + '.jpg', image_sha256='a' * 64,
            catalog_fingerprint='b' * 64, vector=unit())
    assert error.value.status_code == 403


@pytest.mark.parametrize('url', ['https://evil.invalid/image.jpg', '/delivery-photos/1/content', 'data:image/png;base64,x',
    '/media/../private.jpg', '/media/' + 'a' * 32 + '.jpg?token=secret', '/media/' + 'a' * 32 + '.jpg#private'])
def test_no_arbitrary_urls_or_private_proofs_are_indexable(url):
    with pytest.raises(ValueError):
        store.upsert_catalog_image_embedding(NoDatabase(), actor=User(id=1, role='ADMIN', status='ACTIVE'),
            product_id=1, image_url=url, image_sha256='a' * 64, catalog_fingerprint='b' * 64, vector=unit())


@pytest.fixture
def image_pg():
    dsn = getenv('IMAGE_VECTOR_POSTGRES_URL')
    if not dsn:
        pytest.skip('Requires exact disposable image-vector PostgreSQL fixture')
    url = make_url(dsn)
    host='127.0.0.1' if getenv('IMAGE_VECTOR_NETWORK_NONE')=='1' else 'image-vector-test-db'
    assert (url.get_backend_name(), url.host, url.port, url.database, url.username) == (
        'postgresql', host, 5432, 'image_vector_test', 'image_vector_fixture')
    engine = create_engine(url)
    with engine.begin() as db:
        assert db.execute(text('SELECT current_database(),current_user')).one() == ('image_vector_test', 'image_vector_fixture')
        assert not db.execute(text("SELECT 1 FROM pg_tables WHERE schemaname='public'")).first()
        db.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        db.execute(text("DO $$BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api NOLOGIN; END IF; END$$"))
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, autoflush=False)
    with sessions.begin() as db:
        db.add_all([User(id=1, full_name='TEST Admin', email='image-admin@example.invalid', password_hash='unused', role='ADMIN'),
                    User(id=2, full_name='TEST Seller', email='image-seller@example.invalid', password_hash='unused', role='SELLER')])
        db.flush()
        db.add(Seller(id=1, user_id=2, business_name='TEST'))
        db.flush()
        db.add(Shop(id=1, seller_id=1, name='TEST public catalog'))
        db.flush()
        for pid in range(1, 5):
            db.add(Product(id=pid, shop_id=1, name=f'TEST image {pid}', base_price=100000,flower_type='Hoa hồng',color='Đỏ',
                           image_url='/media/' + str(pid) * 32 + '.jpg'))
            db.flush()
            db.add(ProductVariant(id=pid, product_id=pid, name='TEST variant', price=100000, stock_quantity=2))
    try:
        yield sessions, engine
    finally:
        with engine.begin() as db:
            db.execute(text('DROP TABLE IF EXISTS public.product_image_embeddings'))
        Base.metadata.drop_all(engine)
        engine.dispose()


def migrate(engine):
    migration = Path(__file__).resolve().parents[1] / 'migrations/20261209_catalog_image_vectors.up.sql'
    with engine.begin() as db:
        db.exec_driver_sql(migration.read_text(encoding='utf8'))


def index(db, pid, vector, sha=None):
    snapshot = store.catalog_image_snapshots(db, [pid])[pid]
    return store.upsert_catalog_image_embedding(db, actor=db.get(User, 1), product_id=pid,
        image_url=snapshot.image_urls[0], image_sha256=sha or str(pid) * 64,
        catalog_fingerprint=snapshot.fingerprint, vector=vector)


def offline_image_manifest(snapshots):
    return {
        'model': store._namespace(store.MODEL_ID, store.MODEL_REVISION, store.WEIGHTS_SHA256,
                                  store.PREPROCESSING_VERSION),
        'results': [
            {'id': snapshot.product_id, 'image_url': snapshot.image_urls[0], 'image_sha256': 'a' * 64,
             'catalog_fingerprint': snapshot.fingerprint, 'vector': unit()}
            for snapshot in snapshots
        ],
    }


@pytest.mark.parametrize('field, mutation, message', [
    ('model', {'weights_sha256': '0' * 64}, 'namespace'),
    ('row', {'id': []}, 'identity'),
    ('row', {'vector': [1.0]}, '768'),
    ('row', {'image_url': ' /media/' + '1' * 32 + '.jpg'}, 'managed public catalog images'),
    ('row', {'image_url': '/media/product-1-' + 'f' * 64 + '.jpg'}, 'disagrees'),
    ('hashes', {}, 'missing or changed'),
    ('hashes', {'/media/' + '1' * 32 + '.jpg': 'b' * 64}, 'missing or changed'),
    ('repeat', {}, 'Duplicate'),
])
def test_image_import_preflight_rejects_invalid_batch_before_database(field, mutation, message):
    snapshot = store.CatalogImageSnapshot(1, 'c' * 64, ('/media/' + '1' * 32 + '.jpg',))
    manifest = offline_image_manifest([snapshot])
    hashes = {snapshot.image_urls[0]: 'a' * 64}
    if field == 'model':
        manifest['model'].update(mutation)
    elif field == 'row':
        manifest['results'][0].update(mutation)
    elif field == 'hashes':
        hashes = mutation
    else:
        manifest['results'] *= 2
    with pytest.raises(ValueError, match=message):
        preflight_public_image_vectors(NoDatabase(), manifest=manifest, verified_image_hashes=hashes)


def test_postgres_image_import_preflight_uses_current_catalog_without_writes(image_pg):
    sessions, engine = image_pg
    migrate(engine)
    with sessions.begin() as db:
        snapshots = store.catalog_image_snapshots(db, [1, 2])
        manifest = offline_image_manifest(snapshots.values())
        hashes = {row['image_url']: row['image_sha256'] for row in manifest['results']}
    with sessions.begin() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        assert db.scalar(text('SHOW transaction_read_only')) == 'on'
        assert preflight_public_image_vectors(db, manifest=manifest, verified_image_hashes=hashes) == {
            'image_count': 2, 'product_count': 2,
        }
        assert db.scalar(text('SELECT count(*) FROM product_image_embeddings')) == 0
    with sessions.begin() as db:
        db.get(ProductVariant, 2).image_urls = ['/media/' + 'b' * 32 + '.jpg']
    with sessions.begin() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        with pytest.raises(ValueError, match='changed or is ineligible'):
            preflight_public_image_vectors(db, manifest=manifest, verified_image_hashes=hashes)
        assert db.scalar(text('SELECT count(*) FROM product_image_embeddings')) == 0


def test_postgres_migration_idempotence_ranking_scope_stale_images_and_runtime_select_only(image_pg):
    sessions, engine = image_pg
    with sessions() as db:
        assert store.image_index_status(db) == {'ready': False, 'product_count': 0}
    migrate(engine)
    migrate(engine)
    with sessions.begin() as db:
        assert store.image_index_status(db) == {'ready': False, 'product_count': 0}
        index(db, 1, unit(0))
        index(db, 1, unit(0))  # Idempotent upsert.
        index(db, 2, [0.8, 0.6] + [0.] * 766)
        index(db, 3, unit(1))
        assert store.image_index_status(db) == {'ready': True, 'product_count': 3}
        assert db.scalar(text('SELECT count(*) FROM product_image_embeddings')) == 3
        # Retrieval still ranks the synthetic .8/.0 vectors, but the new
        # Owner-requested precision admission must reject both as matches.
        raw=store._image_candidate_rows(db,unit(),[2,3],limit=1)
        assert raw[0][0]==2 and raw[0][1]==pytest.approx(.8)
        assert store.rank_image_candidates(db, unit(), [2, 3], limit=1) == []
        ranked = store.rank_image_candidates(db, unit(), [1, 2, 3])
        assert [pid for pid, _ in ranked] == [1]
        assert ranked[0][1] == pytest.approx(1.)
        db.get(Product, 1).image_url = '/media/' + 'a' * 32 + '.jpg'
        db.flush()
        assert store.rank_image_candidates(db, unit(), [1, 2, 3]) == []
        db.get(ProductVariant, 2).image_urls = ['/media/' + 'b' * 32 + '.jpg']
        db.flush()
        assert [row[0] for row in store._image_candidate_rows(db,unit(),[1,2,3])]==[3]
        assert store.rank_image_candidates(db, unit(), [1, 2, 3]) == []
        db.get(Product, 3).status = 'HIDDEN'
        db.flush()
        assert store.rank_image_candidates(db, unit(), [1, 2, 3]) == []
        assert store.image_index_status(db) == {'ready': False, 'product_count': 0}
        assert db.scalar(select(Order.id)) is None and db.scalar(select(WalletTransaction.id)) is None
    with engine.begin() as db:
        assert db.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings','SELECT')"))
        assert not db.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings','INSERT')"))
        assert not db.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings','UPDATE')"))
        assert not db.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings','DELETE')"))
        assert db.scalar(text("SELECT atttypmod FROM pg_attribute WHERE attrelid='product_image_embeddings'::regclass AND attname='embedding'")) == 768


def test_postgres_index_rejects_stale_snapshot_and_forged_admin(image_pg):
    sessions, engine = image_pg
    migrate(engine)
    with sessions.begin() as db:
        snapshot = store.catalog_image_snapshots(db, [1])[1]
        db.get(Product, 1).image_url = '/media/' + 'f' * 32 + '.jpg'
        db.flush()
        with pytest.raises(ValueError, match='changed'):
            store.upsert_catalog_image_embedding(db, actor=db.get(User, 1), product_id=1,
                image_url=snapshot.image_urls[0], image_sha256='1' * 64,
                catalog_fingerprint=snapshot.fingerprint, vector=unit())
        with pytest.raises(HTTPException):
            store.upsert_catalog_image_embedding(db, actor=User(id=2, role='ADMIN', status='ACTIVE'), product_id=1,
                image_url='/media/' + 'f' * 32 + '.jpg', image_sha256='f' * 64,
                catalog_fingerprint=snapshot.fingerprint, vector=unit())
        assert db.scalar(text('SELECT count(*) FROM product_image_embeddings')) == 0


def test_postgres_null_legacy_gallery_preserves_cover_and_index_namespace(image_pg):
    sessions, engine = image_pg
    migrate(engine)
    with sessions.begin() as db:
        db.get(Product, 1).image_urls = None
        db.flush()
        snapshot = store.catalog_image_snapshots(db, [1])[1]
        assert snapshot.image_urls == ('/media/' + '1' * 32 + '.jpg',)
        index(db, 1, unit())
        assert store.rank_image_candidates(db, unit(), [1])[0] == (1, 1.)
