from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import ast
import sqlite3
from threading import Barrier
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

from app.api import review_management
from app.auth import create_token
from app.database import Base, get_db
from app.main import app
from app.models import Delivery, DeliveryEvent, DeliveryJob, Order, OrderItem, Product, Review, ReviewEvent, SellerOrder, User
from app.services import receipt_service, review_service
from migrate_v4_4_reviews import migrate_copy
from test_full_demo_acceptance import demo_db


def test_backend_seed_leaves_review_aggregates_to_verified_review_writers():
    # The operational seed is guarded for a separate database. Inspect its actual catalog definitions
    # and mutations without starting it or connecting to a configured environment.
    seed = Path(__file__).resolve().parents[1] / "seed.py"
    tree = ast.parse(seed.read_text(encoding="utf-8"))
    derived = {"rating", "review_count"}
    keys = {key.value for node in ast.walk(tree) if isinstance(node, ast.Dict)
            for key in node.keys if isinstance(key, ast.Constant)}
    assert keys.isdisjoint(derived)
    assert not any(isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and node.attr in derived
                   for node in ast.walk(tree))


def verified_order(db, handoff_at, key=81):
    order = Order(id=key, customer_id=1, total_amount=100, status="DELIVERED", shipping_address="Fixture",
                  recipient_name="Buyer", recipient_phone="000", requested_delivery_date=date.today(),
                  created_at=(handoff_at - timedelta(days=10)).replace(tzinfo=None))
    item = OrderItem(id=key, order=order, product_id=1, variant_id=1, seller_id=1, shop_id=1,
                     product_name="Fixture", quantity=1, unit_price=100, line_total=100)
    parcel = SellerOrder(id=key, order=order, seller_id=1, shop_id=1, subtotal=100, status="DELIVERED")
    delivery = Delivery(id=key, seller_order=parcel, shop_id=1, status="DELIVERED", delivery_date=date.today(),
                        recipient_name="Buyer", recipient_phone="000", address="Fixture", time_slot="17:00-18:00")
    job = DeliveryJob(id=key, delivery=delivery, driver_id=1, status="DELIVERED")
    db.add_all([item, job])
    db.flush()
    reported = receipt_service.append_event(db, job, db.get(User, 3), receipt_service.HANDOFF,
        {"order_item_id": item.id, "quantity": 1, "photo_id": 81, "handoff_at": handoff_at.isoformat()})
    receipt_service.append_event(db, job, db.get(User, 1), receipt_service.CONFIRM,
        {"handoff_id": reported.id, "order_item_id": item.id, "status": "VERIFIED",
         "quantity": 1, "verified_quantity": 1, "effective_at": handoff_at.isoformat()})
    return job, reported.id


def test_asgi_lifecycle_permissions_membership_and_edit_deadline(demo_db, monkeypatch):
    db = demo_db["db"]
    sessions = sessionmaker(bind=db.get_bind())
    def session():
        with sessions() as scoped:
            yield scoped
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    h = datetime.now(timezone.utc) - timedelta(days=10)
    job, handoff_id = verified_order(db, h)
    other = User(id=82, email="other@example.com", full_name="Second Buyer", role="CUSTOMER", password_hash="unused")
    db.add(other)
    db.commit()
    tokens = {role: {"Authorization": "Bearer " + create_token(user)}
              for role, user in {**demo_db["users"], "other": other}.items()}
    api = "/api/v1"
    deadline = h + timedelta(days=30)
    now = [deadline - timedelta(microseconds=1)]
    monkeypatch.setattr(review_management, "server_time", lambda: now[0])
    # Do not enter TestClient lifespan; this test injects independent SQL sessions.
    client = TestClient(app)
    try:
        def call(method, path, actor=None, payload=None, status=200):
            resp = client.request(method, api + path, headers=tokens.get(actor, {}), json=payload)
            assert resp.status_code == status, (method, path, resp.status_code)
            return resp.json()
        created = call("POST", "/products/1/reviews", "customer", {"rating": 3, "order_id": 81}, 201)
        rid = created["id"]
        path = f"/reviews/{rid}"
        def edit(fields, status=200, actor="customer"):
            return call("PATCH", path, actor, fields, status)
        def moderate(action, status=200, actor="admin", **fields):
            return call("POST", f"/admin/reviews/{rid}/moderate", actor,
                        {"action": action, "reason": "Fixture decision", **fields}, status)
        def membership(expected):
            public = call("GET", "/products/1/reviews")
            summary = call("GET", "/products/1/reviews/summary")
            db.expire_all()
            product = db.get(Product, 1)
            assert product.rating == expected == summary["average_rating"]
            assert product.review_count == len(public) == summary["review_count"] == int(expected is not None)
        membership(3)
        for field in ("order_id", "customer_id", "product_id", "received_at"):
            edit({field: 1, "rating": 2}, 422)
        edit({"rating": 2}, 404, "other")
        edit({"rating": 2}, 403, "seller")
        call("GET", "/admin/reviews", "customer", status=403)
        assert not call("GET", "/reviews/me", "other")
        assert call("GET", "/reviews/me", "customer")[0]["id"] == rid
        assert call("GET", "/admin/reviews", "admin")[0]["editable"] is False
        assert edit({"rating": 5, "comment": "Saved"})["editable"] is True
        for delta in (timedelta(), timedelta(microseconds=1)):
            now[0] = deadline + delta
            edit({"comment": "After cutoff"}, 409)
        now[0] = deadline - timedelta(microseconds=1)
        for action in ("HIDE", "DISABLE"):
            moderate(action, 403, "seller")
            moderate(action)
            membership(None)
            edit({"rating": 4}, 409)
            moderate(action, 409)
            restored = moderate("RESTORE")
            assert restored["id"] == rid and restored["state"] == "RESTORED"
            membership(5)
        moderate("DELETE")
        membership(None)
        moderate("RESTORE", 409)
        moderate("REJECT_RECOVERY")
        moderate("RECOVER", 422)
        call("POST", "/products/1/reviews", "customer", {"rating": 1, "order_id": 81}, 409)
        restored = moderate("RECOVER", mistaken_deletion_approved=True)
        assert restored["id"] == rid and restored["comment"] == "Saved"
        moderate("RECOVER", 409, mistaken_deletion_approved=True)
        membership(5)
        # Approved correction affects future edit checks only; the accepted edit stays attributed to original H.
        corrected = h - timedelta(seconds=1)
        with sessions.begin() as writer:
            existing = writer.get(DeliveryJob, 81)
            proposal = receipt_service.append_event(writer, existing, writer.get(User, 99), receipt_service.PROPOSE,
                {"handoff_id": handoff_id, "handoff_at": corrected.isoformat()})
            second = User(id=83, email="second-admin@example.com", full_name="Second Admin", role="ADMIN", password_hash="unused")
            writer.add(second)
            writer.flush()
            receipt_service.append_event(writer, existing, second, receipt_service.DECIDE,
                {"handoff_id": handoff_id, "proposal_id": proposal.id, "approved": True})
        edit({"comment": "Too late after correction"}, 409)
        audit = db.query(ReviewEvent).filter_by(review_id=rid).order_by(ReviewEvent.id).all()
        edits = [event for event in audit if event.action == "EDIT"]
        assert len(edits) == 1 and edits[0].actor_user_id == 1
        assert edits[0].effective_h.replace(tzinfo=timezone.utc) == h
        assert edits[0].changes["before"]["rating"] == 3 and edits[0].changes["after"]["rating"] == 5
        assert db.get(Review, rid).comment == "Saved"
        assert {e.action for e in audit} >= {"REJECT_RECOVERY", "RECOVER", "DELETE", "HIDE", "DISABLE", "RESTORE"}
        now[0] = corrected + timedelta(days=29)
        for status in ("REFUNDED", "DISPUTED"):
            db.get(Order, 81).payment_status = status
            db.commit()
            edit({"comment": status})
            membership(5)
    finally:
        client.close()


def test_concurrent_moderation_rounding_and_transaction_rollback(demo_db, tmp_path):
    from app.api.routes import product_review_summary
    from sqlalchemy.exc import IntegrityError

    source = demo_db["db"]
    at = datetime.now(timezone.utc)
    for key, rating in enumerate([4, 4, 4, 5], start=81):
        verified_order(source, at - timedelta(days=1), key)
        source.add(Review(id=key, order_id=key, customer_id=1, product_id=1, rating=rating))
    source.flush()
    product = source.get(Product, 1)
    review_service.rebuild_product_reviews(source, product)
    assert product.rating == Decimal("4.3") and product.review_count == 4
    assert product_review_summary(1, source)["average_rating"] == 4.3
    source.commit()
    path = tmp_path / "concurrency.sqlite"
    with source.get_bind().connect() as conn, closing(sqlite3.connect(path)) as out:
        conn.connection.driver_connection.backup(out)
    engine = create_engine("sqlite:///" + path.as_posix())
    sessions = sessionmaker(bind=engine)
    barrier = Barrier(2)
    request = SimpleNamespace(state=SimpleNamespace(review_received_at=at))

    def moderate(db, action):
        return review_management.moderate_review(84, review_management.ModerationInput(
            action=action, reason="Synthetic moderation"), request, db.get(User, 99), db)

    def simultaneous_hide():
        with sessions() as db:
            barrier.wait(timeout=10)
            try:
                moderate(db, "HIDE")
                return 200
            except HTTPException as exc:
                return exc.status_code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(simultaneous_hide) for _ in range(2)]
            assert sorted(f.result(timeout=20) for f in results) == [200, 409]
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TRIGGER fixture_fail_cache BEFORE UPDATE OF rating ON products "
                                 "BEGIN SELECT RAISE(ABORT, 'fixture cache write failure'); END")
        with sessions() as db, pytest.raises(IntegrityError):
            moderate(db, "RESTORE")
        with sessions() as db:
            assert review_service.current_state(db, db.get(Review, 84)) == "HIDDEN"
            assert db.query(ReviewEvent).filter_by(review_id=84).count() == 1
            product = db.get(Product, 1)
            assert (product.rating, product.review_count) == (4, 3)
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TRIGGER fixture_fail_cache")
        with sessions() as db:
            moderate(db, "RESTORE")
            product = db.get(Product, 1)
            assert (product.rating, product.review_count) == (Decimal("4.3"), 4)
            assert db.query(ReviewEvent).filter_by(review_id=84).count() == 2
    finally:
        engine.dispose()


def test_review_schema_upgrade_copy_and_rollback(tmp_path):
    source, out = (tmp_path / name for name in ("legacy.sqlite", "migrated.sqlite"))
    engine = create_engine("sqlite:///" + source.as_posix())
    with engine.begin() as c:
        ddl = str(CreateTable(Product.__table__).compile(dialect=engine.dialect))
        old = ddl.replace("rating NUMERIC(2, 1),", "rating NUMERIC(2, 1) DEFAULT 4.8 NOT NULL,")
        old = old.replace("review_count INTEGER DEFAULT 0 NOT NULL", "review_count INTEGER")
        assert old != ddl
        c.exec_driver_sql(old)
        Base.metadata.create_all(c, tables=[table for table in Base.metadata.sorted_tables
                                            if table.name not in {"review_events", "review_images"}])
        c.exec_driver_sql("CREATE INDEX fixture_product_index ON products(name)")
        c.exec_driver_sql("CREATE TRIGGER fixture_trigger AFTER UPDATE OF name ON products BEGIN SELECT 1; END")
        c.exec_driver_sql("CREATE TABLE fixture_product_ref(id INTEGER PRIMARY KEY REFERENCES products(id))")
    # Insert legacy rows through the ordinary ORM, with an actual dependent product.
    from app.models import Seller, Shop
    with sessionmaker(bind=engine).begin() as db:
        customer = User(id=1, email="buyer@example.com", full_name="Buyer", password_hash="unused", role="CUSTOMER")
        seller_user = User(id=2, email="seller@example.com", full_name="Seller", password_hash="unused", role="SELLER")
        seller = Seller(id=1, user=seller_user, business_name="Shop")
        shop = Shop(id=1, seller=seller, name="Shop")
        product = Product(id=1, shop=shop, name="Legacy", base_price=10, rating=4.8, review_count=1)
        order = Order(id=1, customer_id=1, total_amount=10, shipping_address="Fixture", recipient_name="Buyer",
                      recipient_phone="000", requested_delivery_date=date.today())
        db.add_all([customer, product, order])
        db.flush()
        db.add(Review(order_id=1, customer_id=1, product_id=1, rating=4, comment="Legacy"))
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO fixture_product_ref VALUES (1)")
        c.exec_driver_sql("ALTER TABLE order_items DROP COLUMN inventory_reservation")
        c.exec_driver_sql("ALTER TABLE users DROP COLUMN session_version")
        c.exec_driver_sql("UPDATE products SET review_count=NULL")
    engine.dispose()
    original = sha256(source.read_bytes()).digest()
    migrate_copy(source, out)
    assert sha256(source.read_bytes()).digest() == original
    with pytest.raises(ValueError):
        migrate_copy(source, out)
    with closing(sqlite3.connect(out)) as db:
        assert db.execute("SELECT rating,review_count FROM products").fetchone() == (None, 0)
        counts = next(c for c in db.execute("PRAGMA table_info(products)") if c[1] == "review_count")
        assert counts[3:5] == (1, "0")
        assert db.execute("SELECT rating,comment FROM reviews").fetchone() == (4, "Legacy")
        assert db.execute("SELECT id FROM fixture_product_ref").fetchone() == (1,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        columns = {c[1]: c for c in db.execute("PRAGMA table_info(order_items)")}
        assert columns["inventory_reservation"][2:5] == ("JSON", 0, None)
        assert any(c[1] == "session_version" and c[3] == 0 for c in db.execute("PRAGMA table_info(users)"))
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('fixture_trigger','fixture_product_index','review_images','review_events')").fetchone()[0] == 4
    # Recovery is switching back to the retained source snapshot. A failed upgrade publishes nothing.
    twice = tmp_path / "twice.sqlite"
    migrate_copy(out, twice)
    with closing(sqlite3.connect(twice)) as db:
        assert db.execute("SELECT rating,review_count FROM products").fetchone() == (None, 0)
        assert sum(col[1] == "inventory_reservation" for col in db.execute("PRAGMA table_info(order_items)")) == 1
    with closing(sqlite3.connect(source)) as db:
        assert db.execute("SELECT rating,review_count FROM products").fetchone() == (4.8, None)
        assert not any(c[1] == "inventory_reservation" for c in db.execute("PRAGMA table_info(order_items)"))
    invalid = tmp_path / "invalid.sqlite"
    with sqlite3.connect(invalid) as db:
        db.execute("CREATE TABLE products(id INTEGER PRIMARY KEY, rating TEXT NOT NULL)")
    from subprocess import CalledProcessError
    failed = tmp_path / "failed.sqlite"
    with pytest.raises(CalledProcessError):
        migrate_copy(invalid, failed)
    assert not failed.exists()
