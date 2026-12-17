"""Actual admitted PostgreSQL/API bridge for the shared browser assistant."""
import json
import os
from pathlib import Path
import threading
import time

from fastapi import FastAPI
import pytest
from sqlalchemy import select

from app.api import routes
from app.config import settings
from app.database import get_db
from app.models import Product, ProductVariant, User, Seller, Shop
from test_image_vector_store import image_pg, migrate, index


@pytest.mark.skipif(os.getenv('FLOWER_IMAGE_DOMAIN_BROWSER') != '1',
                    reason='Requires admitted image PostgreSQL and actual browser/model bridge')
def test_actual_image_domain_browser(image_pg, monkeypatch):
    import uvicorn
    sessions, engine = image_pg
    evidence = Path('/evidence')
    data = json.loads((evidence / 'browser-public-input.json').read_text(encoding='utf8'))
    assert len(data['catalog']) == 4
    migrate(engine)
    declarations=json.loads((Path(__file__).with_name('fixtures')/'image_catalog_declarations.json').read_text(encoding='utf8'))['declarations_by_photo']
    with sessions.begin() as db:
        db.add(User(id=3, full_name='Synthetic image Customer', email='image-customer@example.com',
                    password_hash='unused', role='CUSTOMER', status='ACTIVE'))
        for pid, source in enumerate(data['catalog'], 1):
            db.get(Product, pid).name = 'Synthetic catalogue image ' + str(pid)
            for key,value in declarations[source['image_sha256']].items():setattr(db.get(Product,pid),key,value)
            db.flush()
            index(db, pid, source['vector'], sha=source['image_sha256'])
        db.add(User(id=4,full_name='Synthetic second Seller',email='image-seller-2@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Second TEST Seller'));db.flush()
        db.add(Shop(id=2,seller_id=2,name='Second image TEST Shop',status='ACTIVE'));db.flush()
        first=db.get(Product,1)
        second=Product(id=5,shop_id=2,name=first.name,base_price=120000,image_url=first.image_url,
            flower_type=first.flower_type,color=first.color,material_type=first.material_type)
        db.add(second);db.flush()
        db.add(ProductVariant(id=5,product_id=5,name='Independent TEST SKU',sku='TEST-SECOND-OFFER',price=120000,stock_quantity=7));db.flush()
        index(db,5,data['catalog'][0]['vector'],sha=data['catalog'][0]['image_sha256'])

    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(settings, 'ai_local_visual_search_enabled', True)
    monkeypatch.setattr(settings, 'recovery_mode', False)
    if os.getenv('FLOWER_STANDALONE_VISUAL_BROWSER') == '1':
        monkeypatch.setattr(settings, 'ai_standalone_image_search_enabled', True)
        monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', False)
        monkeypatch.setattr(settings, 'commercial_data_mode', 'TEST')
    # Synthetic configuration selects the exact local production branch only;
    # no remote integration or provider credential is configured or invoked.
    app = FastAPI()
    app.include_router(routes.router, prefix='/api/v1')
    from app.main import storefront_mode
    app.get('/api/v1/storefront-mode')(storefront_mode)
    def session():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = session
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8188, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            assert time.monotonic() < deadline, 'Isolated API did not start'
            time.sleep(.05)
        (evidence / 'browser-ready.json').write_text(json.dumps({'customer': 3}), encoding='utf8')
        deadline = time.monotonic() + 240
        while not (evidence / 'browser-result.json').exists():
            assert time.monotonic() < deadline, 'Actual browser did not finish'
            time.sleep(.1)
        assert json.loads((evidence / 'browser-result.json').read_text())['exit_code'] == 0
    finally:
        server.should_exit = True
        thread.join(5)
