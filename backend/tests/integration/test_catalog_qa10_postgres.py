"""Compare baseline and candidate selective catalog search on disposable PostgreSQL."""

from datetime import timedelta
from statistics import median
from time import perf_counter

from fastapi import Response
from sqlalchemy import event, insert, select, text
from sqlalchemy.orm import selectinload

from app.api import routes
from app.database import SessionLocal, engine
from app.models import InventoryBatch, Product, ProductVariant, Seller, Shop, User


def baseline_search(db, shop_id, term):
    query = select(Product).join(Shop).options(
        selectinload(Product.variants).selectinload(ProductVariant.inventory_batches),
        selectinload(Product.options), selectinload(Product.shop),
    ).where(Product.status == "ACTIVE", Shop.status == "ACTIVE", Product.shop_id == shop_id)
    rows = db.scalars(query.order_by(Product.id.desc())).all()
    terms = routes._norm_text(term).split()
    selected = [row for row in rows if all(word in routes._norm_text(" ".join(filter(None, (
        row.name, row.description, row.flower_type, row.color, row.occasion, row.shop.name,
    )))) for word in terms)]
    # Both access paths must project the Owner-approved authoritative purchase
    # metric. Calling the serializer without evidence intentionally means unknown,
    # whereas this fixture has a verified empty order history (NONE, zero units).
    sales = routes.verified_quantities(db, [row.id for row in selected])
    return [routes._public_product(row, sales) for row in selected]


def seed_catalog(db, shop_id, count):
    ids = db.scalars(insert(Product).returning(Product.id), [
        {"shop_id": shop_id, "name": "Mẫu Đỗ Quyên TEST" if i == 0 else f"Hoa mẫu trang trí {i}",
         "description": "Mô tả hoa trong catalog TEST", "base_price": 40000, "status": "ACTIVE"}
        for i in range(count)
    ]).all()
    variants = db.scalars(insert(ProductVariant).returning(ProductVariant.id), [
        {"product_id": pid, "name": label, "price": 45000, "stock_quantity": 8}
        for pid in ids for label in ("Cơ bản", "Cao cấp")
    ]).all()
    end = routes._business_today() + timedelta(days=10)
    db.execute(insert(InventoryBatch), [
        {"variant_id": vid, "batch_code": "FIXTURE", "expires_at": end, "quantity": 8, "available_quantity": 8}
        for vid in variants
    ])


def test_selective_catalog_measurement(monkeypatch, capsys):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    for size in (1000, 10000):
        with SessionLocal.begin() as db:
            owner = User(email=f"qa10-{size}@example.org", full_name="Fixture Seller", role="SELLER", password_hash="unused")
            shop = Shop(seller=Seller(user=owner, business_name="Fixture"), name=f"Fixture {size}")
            db.add(shop)
            db.flush()
            shop_id = shop.id
            seed_catalog(db, shop_id, size)

        with SessionLocal() as db:
            plan = db.scalars(text("EXPLAIN SELECT products.id, products.name FROM products JOIN shops "
                                   "ON shops.id=products.shop_id WHERE products.shop_id=:shop "
                                   "AND products.status='ACTIVE' AND shops.status='ACTIVE'"), {"shop":shop_id}).all()
        with capsys.disabled():
            print(f"QA10 EXPLAIN {size}: " + " | ".join(plan), flush=True)

        calls = []
        def count_queries(_conn, _cursor, statement, _params, _context, _many):
            if statement.lstrip().upper().startswith("SELECT"):
                calls.append(None)

        def timed(fn):
            attempts, counts, payload = [], [], None
            for _ in range(5):
                calls.clear()
                before = perf_counter()
                with SessionLocal() as db:
                    payload = [row.model_dump_json() for row in fn(db)]
                attempts.append((perf_counter() - before) * 1000)
                counts.append(len(calls))
            return (round(median(attempts), 1), round(max(attempts), 1), max(counts), payload)

        event.listen(engine, "before_cursor_execute", count_queries)
        try:
            baseline = timed(lambda db: baseline_search(db, shop_id, "do quyen"))
            candidate = timed(lambda db: routes.products("do quyen", shop_id=shop_id, db=db))
            broad = [
                (term, timed(lambda db: baseline_search(db, shop_id, term)),
                 timed(lambda db: routes.products(term, shop_id=shop_id, db=db)))
                for term in ("", "trang tri")
            ]
        finally:
            event.remove(engine, "before_cursor_execute", count_queries)
        for term, original, revised in broad:
            assert original[3] == revised[3] and len(revised[3]) == size - bool(term)
            response_bytes = 1 + len(revised[3]) + sum(len(row.encode()) for row in revised[3])
            with capsys.disabled():
                print(f"QA11 CATALOG {size} {'many' if term else 'blank'}: n=5 sequential; "
                      f"p50/p95 ms + selects baseline={original[:3]} candidate={revised[:3]}; "
                      f"JSON array bytes={response_bytes}", flush=True)
        assert candidate[3] == baseline[3] and len(candidate[3]) == 1
        assert candidate[2] < baseline[2]
        with capsys.disabled():
            print(f"QA10 CATALOG {size}: n=5 nearest-rank p95; p50/p95 ms + selects "
                  f"baseline={baseline[:3]} candidate={candidate[:3]}; "
                  f"response_bytes_each={len(candidate[3][0].encode())}", flush=True)


        def request_page(session, **options):
            response = Response()
            rows = routes.public_products(response, shop_id=shop_id, db=session, **options)
            return [row.id for row in rows], response.headers["X-Catalog-Has-More"]

        with SessionLocal.begin() as db:
            full_ids = list(db.scalars(select(Product.id).where(
                Product.shop_id == shop_id).order_by(Product.id.desc())))
            assert request_page(db) == (full_ids[:24], "true")
            assert request_page(db, page=2, page_size=12) == (full_ids[12:24], "true")
            assert request_page(db, q="Đỗ Quyên") == ([full_ids[-1]], "false")
            assert request_page(db, q="do quyen") == ([full_ids[-1]], "false")
            assert request_page(db, q="absent") == ([], "false")
            assert request_page(db, q="trang tri", page=2) == (full_ids[24:48], "true")
            assert request_page(db, max_vnd=44999) == ([], "false")
            assert request_page(db, max_vnd=45000, sort="priceAsc") == (full_ids[:24], "true")
            event.listen(engine, "before_cursor_execute", count_queries)
            try:
                for label, term in (("blank", ""), ("many", "trang tri"), ("one", "do quyen")):
                    calls.clear()
                    selected, _ = request_page(db, q=term)
                    assert len(selected) == (1 if label == "one" else 24)
                    with capsys.disabled():
                        print(f"RC CATALOG SQL {size} {label}: {len(calls)} SELECTs for {len(selected)} rows", flush=True)
            finally:
                event.remove(engine, "before_cursor_execute", count_queries)

            featured = db.get(Shop, shop_id)
            featured.featured_product_ids = [full_ids[-1]]
            db.get(Product, full_ids[0]).status = "INACTIVE"
            db.flush()
            assert request_page(db) == (full_ids[1:25], "true")
            detail = routes.shop_detail(shop_id, db, page=1)
            assert [row.id for row in detail["products"]] == full_ids[1:25]
            assert [row.id for row in detail["featured_products"]] == [full_ids[-1]]
            assert detail["has_more"]
