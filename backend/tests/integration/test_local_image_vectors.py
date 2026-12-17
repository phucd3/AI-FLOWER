"""Image-space migration/ranking under the verified disposable DB guard."""
from pathlib import Path
from copy import deepcopy
import pytest
from sqlalchemy import text
from app.database import SessionLocal, engine
from app.models import Product, ProductVariant, Seller, Shop, User
from app.services import image_vector_store as store
from app.services.catalog_image_indexing import import_public_image_vectors


def test_local_image_migration_scope_stale_images_and_readonly_runtime():
    migration=Path(__file__).resolve().parents[2]/'migrations/20261209_catalog_image_vectors.up.sql'
    with engine.begin() as connection:
        connection.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api NOLOGIN; END IF; END $$"))
        connection.exec_driver_sql(migration.read_text(encoding='utf8'))
        connection.exec_driver_sql(migration.read_text(encoding='utf8'))
        assert connection.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings','SELECT')"))
        for permission in ('INSERT','UPDATE','DELETE'):
            assert not connection.scalar(text("SELECT has_table_privilege('flower_commercial_api','product_image_embeddings',:permission)"),{'permission':permission})
    with SessionLocal.begin() as db:
        before=db.execute(text('SELECT (SELECT count(*) FROM orders),(SELECT count(*) FROM payments),(SELECT count(*) FROM wallet_transactions)')).one()
        admin=User(full_name='Image TEST Admin',email='image-admin@example.invalid',role='ADMIN',password_hash='unused')
        seller_user=User(full_name='Image TEST Seller',email='image-seller@example.invalid',role='SELLER',password_hash='unused')
        db.add_all([admin,seller_user]);db.flush()
        seller=Seller(user_id=seller_user.id,business_name='TEST');db.add(seller);db.flush()
        shop=Shop(seller_id=seller.id,name='Image TEST shop');db.add(shop);db.flush()
        products=[]
        for index in (1,2):
            product=Product(shop_id=shop.id,name='Image TEST '+str(index),base_price=100000,flower_type='Hoa hồng',color='Đỏ',image_url='/media/'+str(index)*32+'.jpg')
            db.add(product);db.flush()
            db.add(ProductVariant(product_id=product.id,name='TEST variant',price=100000,stock_quantity=2))
            products.append(product)
        db.flush()
        snapshots=store.catalog_image_snapshots(db,[row.id for row in products])
        for index,product in enumerate(products):
            store.upsert_catalog_image_embedding(db,actor=admin,product_id=product.id,image_url=product.image_url,
                image_sha256=str(index+1)*64,catalog_fingerprint=snapshots[product.id].fingerprint,
                vector=[float(i==index) for i in range(768)])
        query=[1.]+[0.]*767
        assert store.rank_image_candidates(db,query,[products[1].id])==[]
        assert store.rank_image_candidates(db,query,[row.id for row in products])[0]==(products[0].id,1.)
        batch={'model':{'model_id':store.MODEL_ID,'model_revision':store.MODEL_REVISION,
                       'weights_sha256':store.WEIGHTS_SHA256,'preprocessing_version':store.PREPROCESSING_VERSION},
               'results':[{'id':product.id,'image_url':product.image_url,'image_sha256':str(index+1)*64,
                           'catalog_fingerprint':snapshots[product.id].fingerprint,
                           'vector':[float(i==index) for i in range(768)]}
                          for index,product in enumerate(products)]}
        assert import_public_image_vectors(db,actor=admin,manifest=batch)==2
        assert import_public_image_vectors(db,actor=admin,manifest=batch)==2
        assert db.scalar(text('SELECT count(*) FROM product_image_embeddings'))==2
        bad=deepcopy(batch)
        bad['results'][0]['vector']=[float(i==2) for i in range(768)]
        bad['results'][1]['catalog_fingerprint']='0'*64
        with pytest.raises(ValueError,match='changed'):
            import_public_image_vectors(db,actor=admin,manifest=bad)
        # A rejected later row must not publish the first row's new vector.
        assert store.rank_image_candidates(db,query,[row.id for row in products])[0]==(products[0].id,1.)
        products[0].image_url='/media/'+'f'*32+'.jpg';db.flush()
        assert store.rank_image_candidates(db,query,[row.id for row in products])==[]
        assert db.execute(text('SELECT (SELECT count(*) FROM orders),(SELECT count(*) FROM payments),(SELECT count(*) FROM wallet_transactions)')).one()==before
