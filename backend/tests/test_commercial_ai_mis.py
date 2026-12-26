from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api import commercial_mis, routes
from app.commercial_runtime import EMBEDDING_NAMESPACE
from app.config import settings
from app.database import Base
from app.models import Delivery, FinancialCase, Order, OrderItem, Payment, Product, ProductVariant, SellerOrder, SellerSettlement, User
from app.schemas import AIChatMessageIn, AIChatOut, AIProductCard, AISearchIn
from app.services import academic_gemini
from app.services.intent_model import IntentModelError
from test_academic_gemini import demo_rose
from test_commercial_runtime import commercial_settings
from test_delivery_photo_security import _jpeg_bytes
from test_full_demo_acceptance import demo_db  # pytest fixture


def test_commercial_semantic_uses_distinct_namespace_and_calibrated_cutoff():
    profile = dict(ai_gemini_embedding_enabled=True, ai_embedding_provider="gemini", ai_embedding_model="gemini-embedding-2",
                   ai_embedding_api_key="fixture", ai_embedding_version=EMBEDDING_NAMESPACE, ai_semantic_search_enabled=True)
    with pytest.raises(ValidationError, match="calibrated cutoff"):
        commercial_settings(**profile)
    with pytest.raises(ValidationError, match="namespace"):
        commercial_settings(**{**profile, "ai_embedding_version": "gemini-retrieval-academic-v1"})
    assert commercial_settings(ai_embedding_min_cosine=.8, ai_hybrid_retrieval=True, **profile).ai_hybrid_retrieval


def test_commercial_embedding_accepts_catalog_combinations_without_forwarding_raw_text():
    bouquet = SimpleNamespace(
        flower_type="Lily kép hồng, hoa hồng kem, cẩm chướng, buyer@example.org",
        color="Hồng pastel, kem, trắng, private detail",
        occasion="Sinh nhật, kỷ niệm, Valentine, phone 0900000000",
    )
    document = academic_gemini.controlled_commercial_document(bouquet)
    assert document == "Bó hoa Cẩm chướng Hoa hồng Ly Hồng Pastel Trắng Kỷ niệm Sinh nhật Tình yêu"
    arrangement = SimpleNamespace(flower_type="Cành thông, cam sấy", color="Đỏ, Xanh Lá, Vàng", occasion="Noel")
    assert academic_gemini.controlled_commercial_document(arrangement) == "Bó hoa Cành thông Vàng Xanh Đỏ Giáng sinh"
    assert academic_gemini.controlled_commercial_document(SimpleNamespace(
        flower_type="Unknown details", color="Đỏ", occasion="Sinh nhật")) is None


def test_admin_logistics_only_ranks_fixed_aggregate_alerts_and_falls_back(monkeypatch):
    with pytest.raises(ValidationError, match="configured Gemini key"):
        commercial_settings(ai_gemini_admin_logistics_copilot_enabled=True)
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    keys = ("pending_orders", "cancelled_orders")
    counts = dict(total=4, pending=2, express=0, cancelled=1)
    calls = []
    monkeypatch.setattr(academic_gemini, "_generate", lambda mode, payload: calls.append((mode, json.loads(payload))) or 2)
    assert academic_gemini.logistics_priority(keys, **counts) is None
    assert not calls
    monkeypatch.setattr(settings, "ai_gemini_admin_logistics_copilot_enabled", True)
    assert academic_gemini.logistics_priority(keys[:1], **counts) is None
    assert academic_gemini.logistics_priority(keys, **counts) == 1
    assert calls == [("logistics_priority", {"total_orders": 4, "pending_orders": 2, "express_orders": 0,
                     "cancelled_orders": 1, "options": [{"option": 1, "alert": "pending_orders"},
                                                        {"option": 2, "alert": "cancelled_orders"}]})]
    monkeypatch.setattr(academic_gemini, "_generate", lambda *_: 3)
    assert academic_gemini.logistics_priority(keys, **counts) is None

    def unavailable(*_):
        raise IntentModelError("TEST provider unavailable")

    monkeypatch.setattr(academic_gemini, "_generate", unavailable)
    assert academic_gemini.logistics_priority(keys, **counts) is None


def test_commercial_search_sends_only_enums_and_rechecks_stock(demo_db, monkeypatch):
    db = demo_db["db"]
    product, variant = demo_rose(db)
    customer = demo_db["users"]["customer"]
    calls = []
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", True)
    monkeypatch.setattr(settings, "ai_embedding_min_cosine", .8)
    provider = SimpleNamespace(model_name="gemini-embedding-2", version=EMBEDDING_NAMESPACE,
                               embed_text=lambda text: calls.append(text) or [1.0])
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
    monkeypatch.setattr(routes, "semantic_candidate_ids", lambda *args: [(product.id, .9)])
    payload = AISearchIn(message="Hoa hồng đỏ dưới 250k, email private@example.org")
    result = routes.ai_search(payload, customer, db)
    assert result.retrieval_mode == "semantic" and [row.id for row in result.products] == [product.id]
    assert calls == ["Tìm bó hoa Hoa hồng Đỏ"]
    assert academic_gemini.controlled_commercial_document(product) == "Bó hoa Hoa hồng Đỏ"
    variant.stock_quantity = 0
    db.commit()
    assert not routes.ai_search(payload, customer, db).products
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", False)
    count = len(calls)
    assert routes.ai_search(payload, customer, db).retrieval_mode == "deterministic_fallback"
    assert len(calls) == count


@pytest.mark.parametrize(("occasion_query", "occasion_tags"), [
    ("sinh nhật", "Kỷ niệm, Sinh nhật"),
    ("đám cưới", "Cưới"),
    ("Noel", "Giáng sinh"),
])
@pytest.mark.parametrize("semantic", [False, True])
def test_commercial_assistant_grounds_event_budget_and_stock_in_catalog(
    demo_db, monkeypatch, semantic, occasion_query, occasion_tags,
):
    db = demo_db["db"]
    different_event, _ = demo_rose(db)
    different_event.occasion = "Khai trương"
    different_event.description = f"Không dành cho {occasion_query}."
    matching = Product(
        shop_id=different_event.shop_id, name="Bó hồng dịp tặng", flower_type="Hoa hồng",
        color="Đỏ", base_price=110000, occasion=occasion_tags,
        variants=[
            ProductVariant(name="Bó nhỏ", price=110000, stock_quantity=0),
            ProductVariant(name="Bó vừa", price=190000, stock_quantity=4),
            ProductVariant(name="Bó lớn", price=240000, stock_quantity=8),
        ],
    )
    db.add(matching)
    db.commit()
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", semantic)
    monkeypatch.setattr(settings, "ai_embedding_min_cosine", .8)
    provider = SimpleNamespace(model_name="gemini-embedding-2", version=EMBEDDING_NAMESPACE,
                               embed_text=lambda _: [1.0])
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider if semantic else None)
    monkeypatch.setattr(routes, "semantic_candidate_ids",
                        lambda *args: [(different_event.id, .99), (matching.id, .91)])
    message = f"Hoa {occasion_query} dưới 200k"
    customer = demo_db["users"]["customer"]
    public_chat = routes.ai_chat(AIChatMessageIn(message=message), db)
    search = routes.ai_search(AISearchIn(message=message), customer, db)
    assert search.retrieval_mode == ("semantic" if semantic else "deterministic_fallback")
    for result in (public_chat, search):
        assert [card.id for card in result.products] == [matching.id]
        card = result.products[0]
        assert card.min_price == card.max_price == 190000
        assert [(variant["name"], variant["price"], variant["stock_quantity"]) for variant in card.variants] == [
            ("Bó vừa", 190000, 4),
        ]
        assert {"dịp tặng", "ngân sách"} <= set(card.matched_constraints)
        assert card.eligible_to_order is None

    matching.variants[1].stock_quantity = 0
    db.commit()
    assert not routes.ai_chat(AIChatMessageIn(message=message), db).products
    assert not routes.ai_search(AISearchIn(message=message), customer, db).products


def test_commercial_semantic_followup_sorts_referenced_products_by_verified_price(demo_db, monkeypatch):
    db = demo_db["db"]
    higher, _ = demo_rose(db)
    lower = Product(
        shop_id=higher.shop_id, name="Hồng đỏ giá thấp", flower_type="Hoa hồng", color="Đỏ", base_price=160000,
        variants=[ProductVariant(name="Bó nhỏ", price=160000, stock_quantity=4)],
    )
    unreferenced = Product(
        shop_id=higher.shop_id, name="Hồng đỏ ngoài nhóm", flower_type="Hoa hồng", color="Đỏ", base_price=130000,
        variants=[ProductVariant(name="Bó nhỏ", price=130000, stock_quantity=4)],
    )
    db.add_all([lower, unreferenced])
    db.commit()
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", True)
    monkeypatch.setattr(settings, "ai_embedding_min_cosine", .8)
    provider = SimpleNamespace(model_name="gemini-embedding-2", version=EMBEDDING_NAMESPACE,
                               embed_text=lambda _: [1.0])
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
    monkeypatch.setattr(routes, "semantic_candidate_ids",
                        lambda *args: [(higher.id, .99), (unreferenced.id, .95), (lower.id, .90)])
    result = routes.ai_search(AISearchIn(
        message="Mẫu nào rẻ hơn?",
        conversation=[{"role": "user", "content": "Gợi ý hoa hồng đỏ."},
                      {"role": "assistant", "product_ids": [higher.id, lower.id]}],
    ), demo_db["users"]["customer"], db)

    assert result.retrieval_mode == "semantic"
    assert [card.id for card in result.products] == [lower.id, higher.id]
    assert [card.min_price for card in result.products] == [160000, 180000]


def test_commercial_assistant_current_recipient_overrides_previous_catalog_event(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    previous = [{"role": "user", "content": "Hoa sinh nhật dưới 200k."}]

    followup = routes._parse_ai_context("Đổi sang hoa tặng mẹ.", previous)
    assert followup["occasion"] == "Tặng mẹ"
    assert followup["catalog_occasion"] is None
    assert followup["budget"] == 200000

    explicit_event = routes._parse_ai_context("Hoa tốt nghiệp tặng mẹ.", previous)
    assert explicit_event["occasion"] == explicit_event["catalog_occasion"] == "Tốt nghiệp"
    retained_event = routes._parse_ai_context("Mẫu nào rẻ hơn?", previous)
    assert retained_event["occasion"] == retained_event["catalog_occasion"] == "Sinh nhật"
    for message in ("Hoa cuối tuần.", "Hoa cuoi tuan."):
        calendar_phrase = routes._parse_ai_context(message, [])
        assert calendar_phrase["occasion"] is calendar_phrase["catalog_occasion"] is None
    wedding = routes._parse_ai_context("Hoa cưới tuần sau.", [])
    assert wedding["occasion"] == wedding["catalog_occasion"] == "Cưới"


def test_mis_admin_aggregates_real_methods_only_and_filters_period(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    start, end = date(2026, 11, 26), date(2026, 11, 28)
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    with Session(engine) as db:
        user = User(full_name="Private Fixture", email="private@example.org", password_hash="unused", role="CUSTOMER",
                    created_at=datetime(2026, 11, 26))
        db.add(user)
        db.flush()
        for method, price, day, hour in [("COD", 90, 25, 17), ("PAYOS", 80, 27, 0), ("WALLET", 70, 27, 1),
                                         ("DEMO", 900, 27, 0), ("COD", 1, 27, 17)]:
            when = datetime(2026, 11, day, hour)
            order = Order(customer_id=user.id, total_amount=price, status="DELIVERED", payment_status="PAID", created_at=when,
                          shipping_address="Private", recipient_name="Private", recipient_phone="Private",
                          requested_delivery_date=when.date(), payment=Payment(method=method, amount=price,
                                                                               status="PAID", paid_at=when))
            db.add(order)
            db.flush()
            db.add(SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=price, status="DELIVERED"))
            db.add(OrderItem(order_id=order.id, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                             product_name="Fixture", quantity=1, unit_price=price, line_total=price))
        db.flush()
        with pytest.raises(HTTPException) as denied:
            commercial_mis.overview(start, end, Response(), user=user, db=db)
        assert denied.value.status_code == 403
        admin = SimpleNamespace(role="ADMIN")
        response = Response()
        result = commercial_mis.overview(start, end, response, user=admin, db=db)
        assert response.headers["cache-control"] == "no-store"
        assert result["data_mode"] == "TEST"
        assert result["timezone"] == "Asia/Ho_Chi_Minh"
        assert result["metrics"]["orders"] == 3
        assert result["metrics"]["new_customer_accounts"] == 1
        assert result["metrics"]["repeat_buyers_in_period"] == 1
        assert result["metrics"]["captured_payment_orders"] == 3
        assert Decimal(result["metrics"]["gross_external_collections_vnd"]) == 170
        assert Decimal(result["metrics"]["placed_order_value_vnd"]) == 240
        assert result["order_status_counts"] == {"DELIVERED": 3}
        assert [row["orders"] for row in result["orders_by_day"]] == [1, 2]
        assert result["seller_parcels"] == [{"seller_id": 1, "parcels": 3}]
        assert result["top_products"] == [{"product_id": 1, "units": 3}]
        csv_response = commercial_mis.overview(start, end, Response(), format="csv", user=admin, db=db)
        assert b"gross_external_collections_vnd,170" in csv_response.body and b"Private" not in csv_response.body
        assert b"\r\nTEST," in csv_response.body and b"\r\nLIVE," not in csv_response.body
        with pytest.raises(HTTPException, match="93 days"):
            commercial_mis.overview(start, start, Response(), user=admin, db=db)
        monkeypatch.setattr(settings, "app_env", "academic_demo")
        with pytest.raises(HTTPException) as unavailable:
            commercial_mis.overview(start, end, Response(), user=admin, db=db)
        assert unavailable.value.status_code == 404


def test_financial_mis_reconciles_settled_shop_rows_and_enforces_seller_scope(demo_db, monkeypatch):
    from app.models import Seller, Shop

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    db = demo_db["db"]
    created = datetime(2026, 11, 28, 18, 0)
    paid_at = datetime(2026, 11, 29, 18, 0)
    settled_at = datetime(2026, 11, 30, 18, 0)
    order = Order(customer_id=1, total_amount=163500, subtotal=150000, discount_amount=1500,
                  delivery_fee=15000, status="DELIVERED", payment_status="PAID", shipping_address="Fixture",
                  recipient_name="Fixture", recipient_phone="000", requested_delivery_date=date(2026, 11, 29),
                  created_at=created, payment=Payment(method="PAYOS", amount=163500, status="PAID",
                                                      paid_at=paid_at, transaction_code="MIS-FIXTURE-PAYOS"))
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=100000,
                         commission_amount=5000, seller_payout=95000, status="DELIVERED")
    db.add(parcel)
    db.flush()
    second_shop = Shop(seller_id=1, name="Second Shop")
    db.add(second_shop)
    db.flush()
    second_parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=second_shop.id, subtotal=50000,
                                commission_amount=2500, seller_payout=47500, status="DELIVERED")
    db.add(second_parcel)
    db.flush()
    db.add_all([
        OrderItem(order_id=order.id, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                  product_name="Fixture roses", quantity=2, unit_price=50000, line_total=100000),
        OrderItem(order_id=order.id, seller_id=1, shop_id=second_shop.id, product_id=1, variant_id=1,
                  product_name="Fixture roses", quantity=1, unit_price=50000, line_total=50000),
        Delivery(seller_order_id=parcel.id, shop_id=1, recipient_name="Fixture", recipient_phone="000",
                 address="Fixture", delivery_date=date(2026, 11, 29), time_slot="10:00-11:00",
                 delivery_fee=10000, status="DELIVERED", delivery_type="STANDARD",
                 sla_delivered_at=datetime(2026, 11, 29, 3, 30)),
        Delivery(seller_order_id=second_parcel.id, shop_id=second_shop.id, recipient_name="Fixture", recipient_phone="000",
                 address="Fixture", delivery_date=date(2026, 11, 29), time_slot="10:00-11:00",
                 delivery_fee=5000, status="DELIVERED", delivery_type="EXPRESS",
                 sla_delivered_at=datetime(2026, 11, 29, 3, 30), sla_deadline_at=datetime(2026, 11, 29, 3, 0)),
        SellerSettlement(seller_order_id=parcel.id, goods=100000, commission=5000, shipping_charge=10000,
                         shipping_cost=7000, seller_net=95000, credit=95000, custody="PLATFORM",
                         evidence_ref="mis-fixture-settlement", reviewed_by=99, created_at=settled_at),
        FinancialCase(id="misfixturecase0000000000000001", parcel_id=parcel.id, kind="REFUND", status="APPLIED",
                      request_key="mis-fixture-refund", submitted_by=99, reason_code="GOODWILL",
                      evidence_ref="mis-fixture-refund-proof", details={"goods": "10000", "freight": "2000", "seller_share": "9500", "channel": "WALLET"},
                      reviewed_at=created, reviewed_by=99, created_at=created),
    ])
    db.commit()
    admin = SimpleNamespace(id=99, role="ADMIN")
    seller = demo_db["users"]["seller"]
    report = commercial_mis.admin_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                              user=admin, db=db)
    assert report["trends"][28]["gmv_vnd"] == "150000.00"
    assert report["rows"][0]["created_at"] == "2026-11-29T01:00:00+07:00"
    selected = commercial_mis.admin_finance_mis(date(2026, 11, 30), date(2026, 12, 1), Response(),
                                                 date_basis="paid", user=admin, db=db)
    assert selected["summary"]["parcels"] == 2
    assert selected["trends"][0]["date"] == "2026-11-30"
    settled = commercial_mis.admin_finance_mis(date(2026, 12, 1), date(2026, 12, 2), Response(),
                                                date_basis="settled", user=admin, db=db)
    assert settled["summary"]["parcels"] == 1
    assert Decimal(settled["summary"]["commission_settled_vnd"]) == 5000
    overview = routes.admin_summary(user=admin, db=db)
    assert Decimal(overview["gmv"]) == Decimal(report["summary"]["gmv_vnd"])
    assert Decimal(overview["average_order_value"]) == Decimal(report["summary"]["aov_vnd"])
    assert report["summary"]["parcels"] == 2
    assert Decimal(report["summary"]["gmv_vnd"]) == 150000
    assert report["summary"]["sla_on_time_pct"] == 50
    assert Decimal(report["summary"]["collected_vnd"]) == 163500
    assert Decimal(report["summary"]["sales_after_refunds_vnd"]) == 138500
    assert Decimal(report["summary"]["gross_platform_profit_verified_vnd"]) == 8000
    assert Decimal(report["summary"]["gross_profit_after_refunds_vnd"]) == 5500
    assert report["summary"]["delivery_success_pct"] == overview["delivery_metrics"]["delivery_success_pct"] == 100
    assert report["summary"]["sla_counts"]["LATE"] == 1
    assert report["summary"]["quantity_review_parcels"] == 1
    assert any(row["shop_name"] == db.get(Shop, 1).name for row in report["rows"])
    assert any(row["settlement_status"] == "SETTLED" for row in report["rows"])
    shop_report = commercial_mis.admin_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                                   shop_id=1, user=admin, db=db)
    assert Decimal(shop_report["summary"]["collected_vnd"]) == 109000
    filtered = commercial_mis.admin_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                                 settlement_status="PENDING", user=admin, db=db)
    assert len(filtered["rows"]) == 1 and filtered["rows"][0]["shop_name"] == "Second Shop"
    seller_report = commercial_mis.seller_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                                       shop_id=1, user=seller, db=db)
    assert seller_report["summary"]["parcels"] == 1
    assert seller_report["summary"]["products_sold"] == 0
    assert seller_report["top_products"] == []
    assert report["summary"]["products_sold"] == 1
    with pytest.raises(HTTPException) as denied:
        commercial_mis.seller_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                          user=demo_db["users"]["customer"], db=db)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied_shop:
        commercial_mis.seller_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                          shop_id=987654, user=seller, db=db, format="csv")
    assert denied_shop.value.status_code == 404
    csv_response = commercial_mis.admin_finance_mis(date(2026, 11, 1), date(2026, 12, 1), Response(),
                                                     format="csv", user=admin, db=db)
    assert b"Bloom House" in csv_response.body and b"Second Shop" in csv_response.body and b"mis-fixture" not in csv_response.body
    from csv import DictReader
    parsed = list(DictReader(csv_response.body.decode("utf-8-sig").splitlines()))
    assert csv_response.headers["X-Report-Generated-At"].endswith("+07:00")
    expected = {"GMV VND": 150000, "Thanh toán ghi nhận VND": 163500, "Thu ngoài ví VND": 163500,
                "Hoàn tiền VND": 12000, "Phí giao ghi nhận VND": 15000,
                "Chi phí giao xác minh VND": 7000, "COD chưa xác nhận VND": 0}
    actual = {column: sum(Decimal(row[column] or "0") for row in parsed) for column in expected}
    assert actual == expected
    assert sum(Decimal(row["gmv_vnd"]) for row in report["trends"]) == actual["GMV VND"]
    assert sum(Decimal(row["gmv_vnd"]) for row in report["top_shops"]) == actual["GMV VND"]
    assert report["summary"]["settled_parcels"] == 1 and report["summary"]["seller_revenue_settled_vnd"] == "95000.00"
    order.payment.status = order.payment_status = "PARTIALLY_REFUNDED"
    db.flush()
    paid_products = commercial_mis.sold_products(db, Order.id == order.id)
    assert [product["units"] for product in paid_products] == [1]


def test_sla_classifies_early_late_and_active_with_vietnam_window():
    delivery = SimpleNamespace(
        delivery_type="STANDARD", delivery_date=date(2026, 11, 30), time_slot="08:00-09:00",
        sla_delivered_at=datetime(2026, 11, 30, 0, 0), job=None,
    )
    def check(status, now=datetime(2026, 11, 30, 1, 45)):
        return commercial_mis.parcel_sla(delivery, status, now)

    early = check("DELIVERED")
    assert (early["sla_status"], early["sla_minutes"]) == ("EARLY", 60)
    assert early["sla_end_at"] == "2026-11-30T09:00:00+07:00"
    delivery.sla_delivered_at = datetime(2026, 11, 30, 2, 29)
    late = check("DELIVERED")
    assert (late["sla_status"], late["sla_minutes"]) == ("LATE", 29)
    assert check("DELIVERING")["sla_status"] == "AT_RISK"
    assert check("DELIVERING", datetime(2026, 11, 30, 2, 16))["sla_status"] == "OVERDUE"
    ratings = commercial_mis.delivery_rates([
        {"order_id": 1, "order_status": "DELIVERED", "parcel_status": "DELIVERED", **early},
        {"order_id": 2, "order_status": "READY", "parcel_status": "DELIVERING", **check("DELIVERING")},
    ])
    assert ratings["delivery_progress_pct"] == ratings["order_completion_pct"] == 50
    assert ratings["delivery_success_pct"] == 100
    assert ratings["sla_on_time_pct"] == 0 and ratings["sla_evaluated"] == 1


def test_commercial_driver_location_redacted_for_closed_jobs(demo_db, monkeypatch):
    from app.models import DeliveryJob, DriverProfile

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    db = demo_db["db"]
    profile = db.get(DriverProfile, 1)
    profile.current_lat = Decimal("21.01")
    profile.current_lng = Decimal("105.81")
    job = DeliveryJob(id=901, delivery=Delivery(id=902, delivery_type="EXPRESS"), driver=profile, status="DELIVERED")
    assert routes._driver_job_payload(job)["driver"]["current_lat"] is None
    job.status = "DRIVER_TO_CUSTOMER"
    assert routes._driver_job_payload(job)["driver"]["current_lat"] == Decimal("21.01")




def test_incident_schedule_requests_require_customer_confirmation(demo_db, monkeypatch):
    from app.models import DeliveryEvent, DeliveryJob

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    db = demo_db["db"]
    buyer, seller, admin = (demo_db["users"][role] for role in ("customer", "seller", "admin"))
    old_day = routes._business_today()
    new_day = old_day + timedelta(days=2)
    order = Order(customer_id=buyer.id, total_amount=100, subtotal=90, delivery_fee=10, status="READY",
                  payment_status="PAID", requested_delivery_date=old_day, requested_time_slot="10:00-11:00",
                  shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
                  payment=Payment(method="WALLET", amount=100, status="PAID"))
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=90, status="READY")
    db.add(parcel)
    db.flush()
    delivery = Delivery(seller_order_id=parcel.id, shop_id=1, recipient_name="Fixture", recipient_phone="000",
                        address="Fixture", delivery_date=old_day, time_slot="10:00-11:00",
                        delivery_type="STANDARD", delivery_fee=10, status="WAITING_FOR_DRIVER")
    db.add(delivery)
    db.flush()
    job = DeliveryJob(delivery_id=delivery.id, status="SEARCHING_DRIVER")
    db.add(job)
    db.commit()
    with pytest.raises(HTTPException) as denied:
        routes.delivery_incident(parcel.id, user=buyer, db=db)
    assert denied.value.status_code == 403
    request = routes.request_delivery_incident(parcel.id, "RESCHEDULE", "Khách cần dời giờ", seller, db)
    replay = routes.request_delivery_incident(parcel.id, "RESCHEDULE", "Khách cần dời giờ", seller, db)
    assert request["id"] == replay["id"] and not replay["created"]
    db.rollback()
    proposed = routes.propose_incident_schedule(parcel.id, new_day, "10:00-11:00", "Khách cần dời giờ", admin, db)
    assert delivery.delivery_date == old_day
    assert routes.customer_schedule_proposal(order.id, buyer, db)["id"] == proposed["id"]
    with pytest.raises(HTTPException) as denied:
        routes.confirm_incident_schedule(order.id, proposed["id"], admin, db)
    assert denied.value.status_code == 403
    assert routes.confirm_incident_schedule(order.id, proposed["id"], buyer, db)["status"] == "CONFIRMED"
    assert routes.confirm_incident_schedule(order.id, proposed["id"], buyer, db)["status"] == "CONFIRMED"
    event = db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type == "INCIDENT_SCHEDULE_ACCEPTED"))
    assert event.metadata_json["previous"]["day"] == old_day.isoformat()
    assert event.metadata_json["updated"]["sla_end"].startswith(new_day.isoformat() + "T04:00")
    assert delivery.delivery_date == order.requested_delivery_date == new_day
    assert order.payment.status == "PAID" and job.status == "SEARCHING_DRIVER"


def test_failed_wallet_queue_preserves_evidence_and_requires_separate_approval(demo_db, monkeypatch, tmp_path):
    from app.models import DeliveryEvent, DeliveryJob, DeliveryPhoto, WalletTransaction
    from app.schemas import AdminFailedReturnRefundIn

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    db = demo_db["db"]
    buyer, seller, admin = (demo_db["users"][role] for role in ("customer", "seller", "admin"))
    monkeypatch.setattr(settings, "financial_admin_user_ids", [admin.id])
    today = routes._business_today()
    created = datetime.combine(today, time(hour=0))
    order = Order(customer_id=buyer.id, total_amount=100, subtotal=90, delivery_fee=10, status="FAILED",
                  payment_status="PAID", requested_delivery_date=today, created_at=created,
                  shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
                  payment=Payment(method="WALLET", amount=100, status="PAID", paid_at=created))
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=90, seller_payout=85, status="FAILED")
    db.add(parcel)
    db.flush()
    delivery = Delivery(seller_order_id=parcel.id, shop_id=1, recipient_name="Fixture", recipient_phone="000",
                        address="Fixture", delivery_date=today, time_slot="10:00-11:00", delivery_fee=10, status="FAILED")
    db.add(delivery)
    db.flush()
    job = DeliveryJob(delivery_id=delivery.id, status="FAILED")
    db.add(job)
    db.flush()
    monkeypatch.setattr(settings, "media_root", tmp_path)
    proof = tmp_path / "delivery_photos" / "fixture.jpg"
    proof.parent.mkdir()
    image = _jpeg_bytes()
    proof.write_bytes(image)
    evidence = DeliveryPhoto(delivery_job_id=job.id, driver_id=1, file_path=str(proof),
                            original_filename=proof.name, content_type="image/jpeg", file_size_bytes=len(image))
    db.add(evidence)
    db.flush()
    db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="PHOTO_UPLOADED",
                         to_status="RETURN_PENDING", actor_user_id=admin.id,
                         metadata_json={"photo_id": evidence.id, "phase": "RETURN_TO_SHOP"}))
    db.commit()
    report = commercial_mis.admin_finance_mis(today, today + timedelta(days=1), Response(), user=admin, db=db)
    assert report["summary"]["failed_paid_unresolved_orders"] == 1
    assert Decimal(report["summary"]["failed_paid_outstanding_vnd"]) == 100
    assert Decimal(report["summary"]["seller_revenue_pending_estimate_vnd"]) == 0
    payload = AdminFailedReturnRefundIn(reason="Kiểm tra ảnh trả hàng")
    with pytest.raises(HTTPException) as no_approval:
        routes.admin_refund_failed_return(job.id, payload, admin, db)
    assert no_approval.value.status_code == 409
    db.rollback()
    author_case = routes.request_delivery_incident(parcel.id, "CANCEL_REFUND", "Đã kiểm ảnh", admin, db)
    with pytest.raises(HTTPException) as self_approval:
        routes.review_delivery_incident(parcel.id, author_case["id"], "REFUND_APPROVED", "Kiểm ảnh", admin, db)
    assert self_approval.value.status_code == 403
    db.rollback()
    routes.review_delivery_incident(parcel.id, author_case["id"], "REJECTED", "Yêu cầu do tôi tạo", admin, db)
    maker_case = routes.request_delivery_incident(parcel.id, "CANCEL_REFUND", "Đã trả hàng", seller, db)
    routes.review_delivery_incident(parcel.id, maker_case["id"], "REFUND_APPROVED", "Đủ ảnh trả hàng", admin, db)
    assert Decimal(routes.admin_refund_failed_return(job.id, payload, admin, db)["amount"]) == 100
    assert routes.admin_refund_failed_return(job.id, payload, admin, db)["already_refunded"]
    assert len(db.scalars(select(WalletTransaction).where(WalletTransaction.tx_type == "REFUND")).all()) == 1



def _paid_incident_fixture(ctx, *, failed=False, mode="STANDARD", method="WALLET"):
    from app.models import DeliveryEvent, DeliveryJob, DeliveryPhoto, Wallet, WalletTransaction

    db = ctx["db"]
    buyer, seller, admin = (ctx["users"][role] for role in ("customer", "seller", "admin"))
    today = routes._business_today()
    created = datetime.combine(today, time(hour=0))
    status = "FAILED" if failed else "READY"
    order = Order(customer_id=buyer.id, total_amount=100, subtotal=90, delivery_fee=10, status=status,
                  payment_status="PAID", requested_delivery_date=today, created_at=created,
                  shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
                  payment=Payment(method=method, amount=100, status="PAID", paid_at=created,
                                  transaction_code="verified-incident-test"))
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=90, status=status)
    db.add(parcel)
    db.flush()
    item = OrderItem(order_id=order.id, seller_id=1, shop_id=1, product_id=1, variant_id=1, product_name="Fixture",
                     quantity=2, unit_price=45, line_total=90,
                     inventory_reservation={"source":"VARIANT", "stock_quantity":2, "calendar_id":None})
    db.get(ProductVariant, 1).stock_quantity -= 2
    db.add(item)
    delivery = Delivery(seller_order_id=parcel.id, shop_id=1, recipient_name="Fixture", recipient_phone="000",
                        address="Fixture", delivery_date=today, time_slot="10:00-11:00", delivery_type=mode,
                        sla_started_at=created, sla_deadline_at=created + timedelta(hours=2),
                        delivery_fee=10, status="FAILED" if failed else "WAITING_FOR_DRIVER")
    db.add(delivery)
    db.flush()
    job = DeliveryJob(delivery_id=delivery.id, driver_id=1 if failed else None,
                      status="FAILED" if failed else "SEARCHING_DRIVER")
    db.add(job)
    db.flush()
    if method == "WALLET":
        wallet = Wallet(user_id=buyer.id, balance=0)
        db.add(wallet)
        db.flush()
        db.add(WalletTransaction(wallet_id=wallet.id, tx_type="PAYMENT", amount=100, balance_after=0,
                                 reference_id=str(order.id), status="COMPLETED"))
    photo = None
    if failed:
        photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=1, file_path="fixture.jpg",
                              original_filename="proof.jpg", content_type="image/jpeg", file_size_bytes=10)
        db.add(photo)
        db.flush()
        for name, meta in [
            ("FAILED_DELIVERY_RETURN_STARTED", {"reason_code":"RECIPIENT_UNAVAILABLE"}),
            ("PHOTO_UPLOADED", {"photo_id":photo.id, "phase":"RETURN_TO_SHOP"}),
            ("FAILED_DELIVERY_RETURNED", {"return_photo_count":1}),
        ]:
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=name,
                                 actor_user_id=admin.id, to_status="FAILED", metadata_json=meta))
    db.commit()
    return order, parcel, job, photo, buyer, seller, admin


@pytest.mark.parametrize("retry", [False, True])
def test_paid_delivery_proposal_preserves_finance_and_prior_evidence(demo_db, monkeypatch, retry, tmp_path):
    from app.models import DeliveryEvent, WalletTransaction
    from app.services.delivery_attempts import express_outside_window

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    db = demo_db["db"]
    order, parcel, job, photo, buyer, seller, admin = _paid_incident_fixture(
        demo_db, failed=retry, mode="STANDARD" if retry else "EXPRESS")
    if photo:
        monkeypatch.setattr(settings, "media_root", tmp_path)
        evidence = tmp_path / "delivery_photos" / "return-test.jpg"
        evidence.parent.mkdir()
        evidence.write_bytes(b"disposable return evidence fixture")
        photo.file_path = str(evidence)
        db.commit()
    original_deadline = job.delivery.sla_deadline_at
    stock = db.get(ProductVariant, 1).stock_quantity
    requested = routes.request_delivery_incident(parcel.id, "REDELIVER" if retry else "RESCHEDULE",
                                                  "Khách yêu cầu phương án mới", seller, db)
    day = routes._business_today() + timedelta(days=2)
    proposed = routes.propose_incident_schedule(parcel.id, day, "10:00-11:00", "Kiểm chứng lịch và hàng",
                                               admin, db, request_id=requested["id"],
                                               return_photo_id=photo.id if retry else None, reuse_verified=retry)
    assert job.delivery.sla_deadline_at == original_deadline
    assert routes.customer_schedule_proposal(order.id, buyer, db)["extra_charge_vnd"] == "0"
    result = routes.confirm_incident_schedule(order.id, proposed["id"], buyer, db)
    assert result["status"] == "CONFIRMED" and order.payment.status == "PAID"
    audit = db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type == "INCIDENT_SCHEDULE_ACCEPTED"))
    assert audit.metadata_json["previous"]["sla_end"] == original_deadline.isoformat()
    assert db.get(ProductVariant, 1).stock_quantity == stock
    assert len(db.scalars(select(WalletTransaction)).all()) == 1
    if retry:
        assert job.status == "SEARCHING_DRIVER" and parcel.status == "READY" and job.driver_id is None
        assert routes.count_job_photos(db, job, "RETURN_TO_SHOP") == 0
        assert len(job.photos) == 1 and db.get(DeliveryEvent, audit.id) is not None
        old_driver = demo_db["users"]["driver"]
        assert routes.driver_jobs(True, old_driver, db)[0]["attempt"] == 1
        assert routes.delivery_incident(parcel.id, admin, db)["attempt_count"] == 2
    else:
        assert job.delivery.sla_deadline_at - job.delivery.sla_started_at == timedelta(minutes=120)
        assert express_outside_window(job, job.delivery.sla_started_at - timedelta(seconds=1))
        assert not express_outside_window(job, job.delivery.sla_started_at)
        assert express_outside_window(job, job.delivery.sla_deadline_at)


def test_prepaid_cancellation_records_payos_evidence_without_wallet_credit(demo_db, monkeypatch):
    from app.models import FinancialCase, WalletTransaction
    from app.services import delivery_attempts, financial_reconciliation

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    db = demo_db["db"]
    order, parcel, job, _, _, seller, admin = _paid_incident_fixture(demo_db, method="PAYOS", mode="EXPRESS")
    checker = User(email="checker@example.org", full_name="Checker", password_hash="unused", role="ADMIN", status="ACTIVE")
    db.add(checker)
    db.commit()
    monkeypatch.setattr(settings, "financial_admin_user_ids", [admin.id, checker.id])
    request = routes.request_delivery_incident(parcel.id, "CANCEL_REFUND", "Không thể giao đơn này", seller, db)
    case = routes.submit_prepaid_cancellation(parcel.id, request["id"], "Không còn tài xế", "BIEN-NHAN-TEST-1", admin, db)
    assert delivery_attempts.pending_cancellation(db, job)
    with pytest.raises(HTTPException):
        financial_reconciliation.decide_case(db, case["id"], admin.id, "APPLIED", "EVIDENCE_VERIFIED",
                                             "VERIFIED-TEST", "refund-test-id", Decimal("100"))
    db.rollback()
    financial_reconciliation.decide_case(db, case["id"], checker.id, "APPLIED", "EVIDENCE_VERIFIED",
                                         "VERIFIED-TEST", "refund-test-id", Decimal("100"))
    db.commit()
    assert job.status == parcel.status == order.status == "CANCELLED"
    assert order.payment.status == "REFUNDED"
    assert db.get(ProductVariant, 1).stock_quantity == 100
    assert db.get(FinancialCase, case["id"]).movement_ref == "refund-test-id"
    assert not db.scalars(select(WalletTransaction)).all()


def test_gemini_advice_ranks_only_eligible_products_and_falls_back(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_gemini_llm_enabled", True)
    cards = [AIProductCard(id=i, shop_id=1, name=f"Mẫu hoa {i}", base_price=180000, min_price=180000,
                           stock_quantity=3 if i < 3 else 0, eligible_to_order=i < 3,
                           flower_type="Hoa hồng", color="Đỏ", description="email@example.org") for i in range(1, 4)]
    result = AIChatOut(intent="RECOMMENDATION", reply="Fallback", products=cards)
    parsed = {"normalized": "tang me email@example.org", "flower_type": "Hoa hồng", "budget_max": 250000}
    calls = []
    monkeypatch.setattr(academic_gemini, "_generate", lambda *args: calls.append(args) or 2)
    ranked = academic_gemini.commercial_advice(result, parsed)
    assert ranked.products[0].id == 2 and ranked.products[0].base_price == 180000
    assert ranked.retrieval_mode == "gemini_catalog_advice"
    assert "email@example.org" not in calls[0][1] and "Mẫu hoa" not in calls[0][1]
    monkeypatch.setattr(academic_gemini, "_generate", lambda *_: 3)
    assert academic_gemini.commercial_advice(result, parsed) is result

    def throttled(*_):
        raise IntentModelError("offline")

    monkeypatch.setattr(academic_gemini, "_generate", throttled)
    assert academic_gemini.commercial_advice(result, parsed) is result


def test_commercial_advice_prompts_for_quantity_without_confirming_order(demo_db, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_gemini_llm_enabled", True)
    db = demo_db["db"]
    product, _ = demo_rose(db)
    in_stock = Product(shop_id=product.shop_id, name="Hồng đỏ mới", flower_type="Hoa hồng", color="Đỏ",
                       base_price=190000, variants=[ProductVariant(name="Bó 10 bông", price=190000, stock_quantity=4)])
    sold_out = Product(shop_id=product.shop_id, name="Đã hết", flower_type="Hoa hồng", color="Đỏ", base_price=170000,
                       variants=[ProductVariant(name="Bó 10 bông", price=170000, stock_quantity=0)])
    db.add_all([in_stock, sold_out])
    db.commit()
    calls = []
    monkeypatch.setattr(academic_gemini, "_generate", lambda mode, data: calls.append((mode, json.loads(data))) or 2)

    def ask(message, conversation=None):
        return routes.ai_search(AISearchIn(message=message, conversation=conversation or []),
                                demo_db["users"]["customer"], db)

    message = "Gợi ý hoa hồng đỏ tặng mẹ khoảng 200k"
    result = ask(message)
    assert result.retrieval_mode == "gemini_catalog_advice"
    assert [card.id for card in result.products] == [in_stock.id, product.id]
    assert all(card.eligible_to_order is None and card.requested_quantity is None for card in result.products)
    assert "Bạn cần bao nhiêu" in result.reply and in_stock.name in result.reply
    assert len(calls) == 1
    mode, request = calls[0]
    assert mode == "catalog_advice" and request["budget_target_vnd"] == 200000 and request["recipient"] == "mother"
    assert [option["requested_units"] for option in request["options"]] == [None, None]
    assert [option["available_units"] for option in request["options"]] == [5, 4]

    followup = ask("Mẫu nào rẻ hơn?", [{"role": "user", "content": message},
                                       {"role": "assistant", "product_ids": [in_stock.id, product.id]}])
    assert followup.retrieval_mode == "deterministic_fallback"
    assert [card.id for card in followup.products] == [product.id, in_stock.id]
    assert len(calls) == 1


def test_commercial_assistant_shows_made_to_order_without_verifying_availability(demo_db, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_gemini_llm_enabled", True)
    db = demo_db["db"]
    product, variant = demo_rose(db)
    product.flower_type = "Lily kép hồng"
    product.color = "Hồng"
    variant.availability_type = "MADE_TO_ORDER"
    other = Product(shop_id=product.shop_id, name="Bó ly hồng", flower_type="Ly", color="Hồng", base_price=190000,
                    variants=[ProductVariant(name="Bó 10 bông", price=190000, availability_type="MADE_TO_ORDER",
                                             stock_quantity=0)])
    db.add(other)
    db.commit()
    requests = []
    monkeypatch.setattr(academic_gemini, "_generate", lambda mode, data: requests.append(json.loads(data)) or 1)
    customer = demo_db["users"]["customer"]

    advice = routes.ai_search(AISearchIn(message="Gợi ý hoa ly hồng"), customer, db)
    assert advice.retrieval_mode == "gemini_catalog_advice"
    assert {card.id for card in advice.products} == {product.id, other.id}
    assert {card.min_price for card in advice.products} == {180000, 190000}
    assert all(card.stock_quantity == 0 and card.eligible_to_order is None for card in advice.products)
    assert all(option["availability"] == "MADE_TO_ORDER" and option["available_units"] is None
               for option in requests[0]["options"])
    assert "Mẫu này làm theo đơn" in advice.reply and "còn hàng" not in advice.reply

    for message in ("Gợi ý 10 bông hoa ly hồng", "Gợi ý hoa ly hồng giao hôm nay"):
        constrained = routes.ai_search(AISearchIn(message=message), customer, db)
        assert not constrained.products
    assert len(requests) == 1


def test_commercial_vision_allowlist_and_seller_hints_are_controlled(monkeypatch):
    image = b"owner-fixture"
    digest = sha256(image).hexdigest()
    with pytest.raises(ValidationError, match="approved images and Owner Customer accounts"):
        commercial_settings(ai_gemini_vision_enabled=True, ai_gemini_api_key="fixture")
    commercial_settings(ai_gemini_vision_enabled=True, ai_gemini_api_key="fixture",
                        commercial_owner_customer_ids={7}, commercial_vision_image_sha256={digest})
    for key, value in (('app_env', 'commercial_live'), ('ai_gemini_vision_enabled', True),
                       ('ai_gemini_seller_copilot_enabled', True), ('commercial_owner_customer_ids', {7}),
                       ('commercial_vision_image_sha256', {digest})):
        monkeypatch.setattr(settings, key, value)
    calls = []
    monkeypatch.setattr(academic_gemini, "_generate", lambda *args: calls.append(args) or ["review_stock", "untrusted claim"])
    assert academic_gemini.approved_commercial_vision(image, "image/png", 8) is None
    assert academic_gemini.approved_commercial_vision(image + b"changed", "image/png", 7) is None
    assert calls == []
    assert academic_gemini.approved_commercial_vision(image, "image/png", 7)
    assert academic_gemini.academic_seller_hints("Hoa hồng", "Đỏ") == ["Đối chiếu tồn kho của từng biến thể trước khi đăng."]
    assert academic_gemini.academic_seller_hints("email@example.org", "Đỏ") == []
    assert calls == [("vision", image, "image/png"), ("seller", "Hoa hồng", "Đỏ")]


def test_commercial_controlled_query_supports_commercial_aliases(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    assert academic_gemini.controlled_query({
        "flower_type": "Cành thông", "color": "Đỏ", "occasion": "Giáng sinh",
    }) == "Tìm bó hoa Cành thông Đỏ Giáng sinh"


def test_product_mutations_sync_embeddings_and_survive_provider_failure(demo_db, monkeypatch):
    from sqlalchemy import text as sql_text
    from app.schemas import ProductCreateIn, ProductUpdateIn, ProductVariantIn
    from app.services.embedding_service import EmbeddingProviderError

    db = demo_db["db"]
    seller = demo_db["users"]["seller"]
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_gemini_embedding_enabled", True)

    db.execute(sql_text("""
        CREATE TABLE IF NOT EXISTS product_embeddings (
            product_id INTEGER NOT NULL,
            embedding_model TEXT NOT NULL,
            embedding_version TEXT NOT NULL,
            embedding TEXT NOT NULL,
            document_hash TEXT NOT NULL,
            embedded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, embedding_model, embedding_version)
        )
    """))
    db.commit()

    upserts = []
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: SimpleNamespace(
        model_name="gemini-embedding-2", version=EMBEDDING_NAMESPACE,
    ))

    def fake_upsert(_db, product_id, document, provider):
        upserts.append((product_id, document))
        _db.execute(sql_text("""
            INSERT INTO product_embeddings (product_id, embedding_model, embedding_version, embedding, document_hash)
            VALUES (:pid, :m, :v, '[]', :h)
            ON CONFLICT (product_id, embedding_model, embedding_version) DO UPDATE SET document_hash=EXCLUDED.document_hash
        """), {"pid": product_id, "m": provider.model_name, "v": provider.version, "h": document})
        return True

    monkeypatch.setattr(routes, "upsert_product_embedding", fake_upsert)

    created = routes.create_seller_product(
        ProductCreateIn(
            name="Bó hoa cành thông Noel",
            flower_type="Cành thông",
            color="Đỏ",
            occasion="Giáng sinh",
            base_price=Decimal("250000"),
            variants=[ProductVariantIn(name="Tiêu chuẩn", price=Decimal("250000"), stock_quantity=5)],
        ),
        seller,
        db,
    )
    assert upserts[-1] == (created.id, "Bó hoa Cành thông Đỏ Giáng sinh")
    assert db.execute(sql_text("SELECT count(*) FROM product_embeddings WHERE product_id=:pid"), {"pid": created.id}).scalar_one() == 1

    routes.update_seller_product(
        created.id,
        ProductUpdateIn(
            name="Bó hoa đồng tiền mới",
            flower_type="Đồng tiền",
            color="Hồng",
            occasion="Sinh nhật",
            base_price=Decimal("280000"),
            variants=[ProductVariantIn(id=created.variants[0].id, name="Tiêu chuẩn", price=Decimal("280000"), stock_quantity=5)],
        ),
        seller,
        db,
    )
    assert upserts[-1] == (created.id, "Bó hoa Đồng tiền Hồng Sinh nhật")

    routes.delete_seller_product(created.id, seller, db)
    assert db.execute(sql_text("SELECT count(*) FROM product_embeddings WHERE product_id=:pid"), {"pid": created.id}).scalar_one() == 0

    def failing_upsert(*_args):
        raise EmbeddingProviderError("quota exhausted")

    monkeypatch.setattr(routes, "upsert_product_embedding", failing_upsert)
    survived = routes.create_seller_product(
        ProductCreateIn(
            name="Bó hoa hồng dự phòng",
            flower_type="Hoa hồng",
            color="Đỏ",
            base_price=Decimal("200000"),
            variants=[ProductVariantIn(name="Tiêu chuẩn", price=Decimal("200000"), stock_quantity=3)],
        ),
        seller,
        db,
    )
    assert survived.id > 0


def test_failed_payos_refund_has_explicit_freight_and_customer_channel(demo_db, monkeypatch, tmp_path):
    from app.models import FinancialCase, WalletTransaction
    from app.services import financial_reconciliation

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    media = tmp_path / "delivery_photos"
    media.mkdir()
    monkeypatch.setattr(settings, "media_root", tmp_path)
    monkeypatch.setattr(routes, "_MEDIA_DIR", media)
    db = demo_db["db"]
    order, parcel, job, photo, buyer, seller, admin = _paid_incident_fixture(demo_db, failed=True, method="PAYOS")
    proof = media / "return.jpg"
    image = _jpeg_bytes()
    proof.write_bytes(image)
    photo.file_path = str(proof)
    photo.file_size_bytes = len(image)
    checker = User(id=101, email="refund-checker@example.org", full_name="Checker", password_hash="unused", role="ADMIN", status="ACTIVE")
    db.add(checker)
    db.commit()
    monkeypatch.setattr(settings, "financial_admin_user_ids", {admin.id, checker.id})
    assert routes.delivery_incident_queue(seller,db)[0]["parcel_id"] == parcel.id
    with pytest.raises(HTTPException) as denied:
        routes.cancel_seller_order_delivery(parcel.id,seller,db)
    assert denied.value.status_code == 403
    inspected = routes.inspect_incident_return(parcel.id, photo.id, "DAMAGED", "Xác nhận hoa hư hỏng", seller, db)
    request = routes.request_delivery_incident(parcel.id,"CANCEL_REFUND","Khách từ chối nhận",seller,db)
    case = routes.submit_failed_incident_refund(parcel.id,request["id"],Decimal(90),Decimal(0),"Xét riêng phí giao",
                                                "TEST-INVOICE",admin,db)
    assert routes.delivery_incident(parcel.id,admin,db)["return_inspection"]["id"] == inspected["id"]
    row = db.get(FinancialCase,case["id"])
    assert row.details["freight"] == "0.00"
    with pytest.raises(HTTPException):
        financial_reconciliation.decide_case(db,case["id"],admin.id,"APPLIED","EVIDENCE_VERIFIED","TEST-CHECK",
                                             "external-refund-test",Decimal(90))
    db.rollback()
    financial_reconciliation.decide_case(db,case["id"],checker.id,"APPLIED","EVIDENCE_VERIFIED","TEST-CHECK",
                                         "external-refund-test",Decimal(90))
    db.commit()
    assert order.payment.status == "PARTIALLY_REFUNDED" and parcel.status == "FAILED"
    assert not db.scalars(select(WalletTransaction)).all()


def test_crm_customer_rfm_is_paid_delivered_refund_aware_and_shop_scoped(demo_db):
    from app.models import Seller, Shop, Voucher, VoucherRedemption

    db = demo_db["db"]
    customer = demo_db["users"]["customer"]
    seller = demo_db["users"]["seller"]
    admin = demo_db["users"]["admin"]
    created = datetime(2026, 11, 29, 10)
    order = Order(customer_id=customer.id, total_amount=120000, subtotal=100000, status="DELIVERED",
                  payment_status="PARTIALLY_REFUNDED", shipping_address="private address", recipient_name="Private",
                  recipient_phone="private phone", requested_delivery_date=date(2026, 11, 29), created_at=created,
                  payment=Payment(method="PAYOS", amount=120000, status="PARTIALLY_REFUNDED", paid_at=created,
                                  transaction_code="CRM-PAID-DELIVERED"))
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=80000, status="DELIVERED")
    db.add(parcel)
    db.flush()
    db.add(FinancialCase(id="crmfixturecase00000000000000001", parcel_id=parcel.id, kind="REFUND", status="APPLIED",
                         request_key="crm-refund-1", submitted_by=admin.id, reason_code="PARTIAL_RETURN",
                         evidence_ref="crm-refund-proof", details={"goods": "10000", "freight": "0", "seller_share": "9000"},
                         reviewed_by=admin.id, reviewed_at=created))
    other_customer = User(full_name="Other Customer", email="other-customer@example.org", password_hash="unused", role="CUSTOMER")
    dormant_customer = User(full_name="No Purchase Customer", email="no-purchase@example.org", password_hash="unused", role="CUSTOMER")
    refunded_customer = User(full_name="Refunded Customer", email="fully-refunded@example.org", password_hash="unused", role="CUSTOMER")
    other_seller_user = User(full_name="Other Seller", email="other-seller@example.org", password_hash="unused", role="SELLER")
    db.add_all((other_customer, dormant_customer, refunded_customer, other_seller_user))
    db.flush()
    extra_shop = Shop(seller_id=1, name="Shop phụ cùng Seller")
    db.add(extra_shop)
    db.flush()
    db.add(SellerOrder(order_id=order.id, seller_id=1, shop_id=extra_shop.id, subtotal=20000, status="DELIVERED"))
    other_seller = Seller(user_id=other_seller_user.id, business_name="Other Shop Owner")
    db.add(other_seller)
    db.flush()
    other_shop = Shop(seller_id=other_seller.id, name="Other Shop")
    db.add(other_shop)
    db.flush()
    other_order = Order(customer_id=other_customer.id, total_amount=50000, subtotal=50000, status="DELIVERED",
                        payment_status="PAID", shipping_address="private", recipient_name="Private", recipient_phone="Private",
                        requested_delivery_date=date(2026, 11, 29), created_at=created,
                        payment=Payment(method="PAYOS", amount=50000, status="PAID", paid_at=created,
                                        transaction_code="CRM-OTHER-SELLER"))
    db.add(other_order)
    db.flush()
    db.add(SellerOrder(order_id=other_order.id, seller_id=other_seller.id, shop_id=other_shop.id,
                       subtotal=50000, status="DELIVERED"))
    refunded_order = Order(customer_id=refunded_customer.id, total_amount=50000, subtotal=50000, status="DELIVERED",
                           payment_status="REFUNDED", shipping_address="private", recipient_name="Private", recipient_phone="Private",
                           requested_delivery_date=date(2026, 11, 29), created_at=created,
                           payment=Payment(method="PAYOS", amount=50000, status="REFUNDED", paid_at=created,
                                           transaction_code="CRM-FULLY-REFUNDED"))
    db.add(refunded_order)
    db.flush()
    db.add(SellerOrder(order_id=refunded_order.id, seller_id=1, shop_id=1, subtotal=50000, status="DELIVERED"))
    db.commit()

    admin_report = commercial_mis.admin_crm_customers(Response(), user=admin, db=db)
    customer_row = next(row for row in admin_report["customers"] if row["customer_id"] == customer.id)
    assert customer_row["transaction_count"] == 1
    assert Decimal(customer_row["gross_purchase_vnd"]) == 120000
    assert Decimal(customer_row["customer_refunded_vnd"]) == 10000
    assert Decimal(customer_row["seller_refund_share_vnd"]) == 9000
    assert Decimal(customer_row["net_purchase_vnd"]) == 110000
    assert customer_row["rfm_status"] == "MEASURED"
    assert any(row["customer_id"] == other_customer.id for row in admin_report["customers"])
    no_purchase = next(row for row in admin_report["customers"] if row["customer_id"] == dormant_customer.id)
    assert no_purchase["transaction_count"] == 0 and no_purchase["rfm_status"] == "NO_QUALIFYING_TRANSACTIONS"
    refunded = next(row for row in admin_report["customers"] if row["customer_id"] == refunded_customer.id)
    assert refunded["transaction_count"] == 0 and refunded["rfm_status"] == "NO_QUALIFYING_TRANSACTIONS"
    assert admin_report["segmentation_status"] == "UNCONFIGURED"

    seller_report = commercial_mis.seller_crm_customers(Response(), user=seller, db=db)
    seller_row = next(row for row in seller_report["customers"] if row["customer_id"] == customer.id)
    assert seller_row["customer_name"] == customer.full_name
    assert all(row["customer_id"] != other_customer.id for row in seller_report["customers"])
    assert all(row["customer_id"] != refunded_customer.id for row in seller_report["customers"])
    assert "email" not in seller_row and "phone" not in seller_row and "address" not in seller_row
    assert Decimal(seller_row["customer_refunded_vnd"]) == 10000
    assert Decimal(seller_row["seller_refund_share_vnd"]) == 9000
    assert Decimal(seller_row["net_purchase_vnd"]) == 90000
    assert seller_row["transaction_count"] == 1 and Decimal(seller_row["gross_purchase_vnd"]) == 100000
    seller_profile = commercial_mis.seller_crm_customer_detail(customer.id, user=seller, db=db)
    assert len(seller_profile["order_history"]) == 1
    assert seller_profile["order_history"][0]["customer_refunded_vnd"] == "10000"
    assert "email" not in seller_profile and "phone" not in seller_profile
    csv_response = commercial_mis.seller_crm_customers(Response(), format="csv", user=seller, db=db)
    assert b"customer@example.com" not in csv_response.body
    injected = commercial_mis._crm_csv([{"customer_id": 999, "customer_name": "=HYPERLINK(\"https://bad\")",
        "transaction_count": 1, "last_purchase_at": None, "recency_days": 0, "gross_purchase_vnd": "1",
        "net_purchase_vnd": "1", "segment":"NEW", "rfm_status": "MEASURED"}], Response(), "test.csv")
    assert b"'=HYPERLINK" in injected.body

    with pytest.raises(HTTPException) as denied:
        commercial_mis.seller_crm_customers(Response(), user=customer, db=db)
    assert denied.value.status_code == 403

    filtered = commercial_mis.admin_crm_customers(Response(), start=date(2026, 11, 29), end=date(2026, 11, 30),
        search=str(customer.id), user=admin, db=db)
    assert filtered["total"] == 1 and filtered["summary"]["qualifying_transactions"] == 1
    assert filtered["from"] == "2026-11-29" and filtered["timezone"] == "Asia/Ho_Chi_Minh"
    paged = commercial_mis.admin_crm_customers(Response(), offset=1, limit=1, user=admin, db=db)
    assert paged["total"] >= 4 and len(paged["customers"]) == 1
    with pytest.raises(HTTPException) as unapproved:
        commercial_mis.admin_crm_customers(Response(), segment="VIP", user=admin, db=db)
    assert unapproved.value.status_code == 409
    with pytest.raises(HTTPException) as bad_page:
        commercial_mis.admin_crm_customers(Response(), limit=201, user=admin, db=db)
    assert bad_page.value.status_code == 422

    voucher = Voucher(code="OTHER-CAMPAIGN", name="Ưu đãi TEST", discount_type="FIXED",
                      discount_value=100, scope="SHOP", shop_id=other_shop.id)
    db.add(voucher)
    db.flush()
    campaign_id = commercial_mis.create_crm_campaign_draft(commercial_mis.CRMCampaignDraftIn(
        name="Chăm sóc TEST", scope="SHOP", shop_id=other_shop.id, voucher_id=voucher.id,
        budget_vnd=2000, funded_by="SELLER"), user=admin, db=db)["id"]
    preview = commercial_mis.preview_crm_campaign(campaign_id, user=admin, db=db)
    assert preview["audience_count"] == 1
    assert commercial_mis.approve_crm_campaign(campaign_id, user=admin, db=db)["status"] == "APPROVED"
    campaign = db.get(commercial_mis.CRMCampaign, campaign_id)
    redemption = VoucherRedemption(voucher_id=voucher.id, order_id=other_order.id,
        customer_id=other_customer.id, code=voucher.code, discount_amount=100,
        created_at=campaign.approved_at - timedelta(seconds=1))
    db.add(redemption)
    db.commit()
    assert commercial_mis.report_crm_campaign(campaign_id, user=admin, db=db)["redemptions"] == 0
    redemption.created_at = campaign.approved_at
    db.commit()
    report = commercial_mis.report_crm_campaign(campaign_id, user=admin, db=db)
    assert report["redemptions"] == 1 and Decimal(report["discount_cost_vnd"]) == 100
    assert Decimal(report["goods_at_checkout_vnd"]) == 50000 and report["historical_net_revenue_vnd"] is None
    commercial_mis.pause_crm_campaign(campaign_id, user=admin, db=db)
    assert campaign.approved_at and campaign.paused_at
    redemption.created_at = campaign.paused_at
    db.commit()
    assert commercial_mis.report_crm_campaign(campaign_id, user=admin, db=db)["redemptions"] == 0


def test_crm_loyalty_excludes_expired_grants_from_available_balance(demo_db):
    from datetime import timezone

    from app.crm_models import CRMLoyaltyLedger

    db, customer = demo_db["db"], demo_db["users"]["customer"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add_all([
        CRMLoyaltyLedger(customer_id=customer.id, entry_type="EARN", source_ref="expired-fixture",
            points_delta=10, points_balance_after=10, expires_at=now - timedelta(seconds=1)),
        CRMLoyaltyLedger(customer_id=customer.id, entry_type="EARN", source_ref="active-fixture",
            points_delta=3, points_balance_after=13, expires_at=now + timedelta(days=1)),
    ])
    db.commit()
    balance = commercial_mis.crm_customer_loyalty(user=customer, db=db)
    assert balance["balance_points"] == 3
    assert sum(event["points_delta"] for event in balance["entries"]) == 13


def test_crm_customer_preferences_consent_ticket_and_unapproved_policy_are_controlled(demo_db):
    from app.api.commercial_mis import (CRMConsentIn, CRMCampaignDraftIn, CRMPolicyDraftIn,
        CRMProfileUpdate, CRMTicketAction, CRMTicketCreate)
    from app.crm_models import CRMMarketingConsentEvent, CRMSupportTicketEvent

    db = demo_db["db"]
    customer, seller, admin = (demo_db["users"][key] for key in ("customer", "seller", "admin"))
    assert commercial_mis.crm_customer_profile(user=customer, db=db)["preferred_flowers"] == []
    profile = commercial_mis.update_crm_customer_profile(CRMProfileUpdate(
        preferred_flowers=["Hoa hồng"], preferred_colors=["Hồng nhạt"], budget_min_vnd=100000,
        budget_max_vnd=500000, special_occasions=[{"type": "birthday", "date": "12-10"}]), user=customer, db=db)
    assert profile["preferred_flowers"] == ["Hoa hồng"] and Decimal(profile["budget_max_vnd"]) == 500000
    with pytest.raises(HTTPException) as invalid_budget:
        commercial_mis.update_crm_customer_profile(CRMProfileUpdate(budget_min_vnd=500, budget_max_vnd=100), user=customer, db=db)
    assert invalid_budget.value.status_code == 422

    consent = commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="GRANTED"),
        idempotency_key="crm-consent-1", user=customer, db=db)
    repeated = commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="GRANTED"),
        idempotency_key="crm-consent-1", user=customer, db=db)
    assert consent == repeated and db.query(CRMMarketingConsentEvent).count() == 1
    with pytest.raises(HTTPException) as collision:
        commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="REVOKED"),
            idempotency_key="crm-consent-1", user=customer, db=db)
    assert collision.value.status_code == 409
    commercial_mis.set_crm_customer_consent(CRMConsentIn(channel="EMAIL", decision="REVOKED"),
        idempotency_key="crm-consent-2", user=customer, db=db)
    assert commercial_mis.crm_customer_consents(user=customer, db=db)["current"][0]["decision"] == "REVOKED"

    ticket = commercial_mis.create_crm_ticket(CRMTicketCreate(category="GENERAL", subject="Hỗ trợ tài khoản",
        description="Tôi cần cập nhật tùy chọn tài khoản."), user=customer, db=db)
    assert ticket["status"] == "OPEN" and ticket["sla_status"] == "NOT_CONFIGURED"
    assert commercial_mis.crm_customer_tickets(user=customer, db=db)["tickets"][0]["id"] == ticket["id"]
    with pytest.raises(HTTPException) as seller_cannot_create:
        commercial_mis.create_crm_ticket(CRMTicketCreate(category="GENERAL", subject="Không được phép",
            description="Seller không thể tạo ticket giả khách hàng."), user=seller, db=db)
    assert seller_cannot_create.value.status_code == 403
    result = commercial_mis.admin_crm_ticket_action(ticket["id"], CRMTicketAction(
        status="IN_PROGRESS", message="Đã tiếp nhận và đang xử lý."), user=admin, db=db)
    assert result["status"] == "IN_PROGRESS" and len(result["history"]) == 2
    assert db.query(CRMSupportTicketEvent).count() == 2

    with pytest.raises(HTTPException) as seller_policy:
        commercial_mis.create_crm_policy_draft(CRMPolicyDraftIn(policy_type="RFM",
            policy_json={"new_order_count":1,"returning_order_count_min":2,"loyal_order_count_min":5,
                "loyal_window_days":180,"vip_spend_min_vnd":5000000,"vip_window_days":365,
                "at_risk_days":90,"inactive_days":180}), user=seller, db=db)
    assert seller_policy.value.status_code == 403
    policy = commercial_mis.create_crm_policy_draft(CRMPolicyDraftIn(policy_type="RFM",
        policy_json={"new_order_count":1,"returning_order_count_min":2,"loyal_order_count_min":5,
            "loyal_window_days":180,"vip_spend_min_vnd":5000000,"vip_window_days":365,
            "at_risk_days":90,"inactive_days":180}), user=admin, db=db)
    assert policy["status"] == "DRAFT" and policy["activation_status"] == "ADMIN_CONFIRMATION_REQUIRED"
    with pytest.raises(HTTPException) as unapproved_segment:
        commercial_mis.admin_crm_customers(Response(), segment="VIP", user=admin, db=db)
    assert unapproved_segment.value.status_code == 409
    preview = commercial_mis.preview_crm_policy(policy["id"], user=admin, db=db)
    assert preview["status"] == "DRAFT_PREVIEW" and "VIP" in preview["counts"]
    assert commercial_mis.confirm_crm_policy(policy["id"], user=admin, db=db)["status"] == "APPROVED"
    assert commercial_mis.admin_crm_customers(Response(), segment="VIP", user=admin, db=db)["total"] == 0
    campaign = commercial_mis.create_crm_campaign_draft(CRMCampaignDraftIn(name="VIP chăm sóc", scope="PLATFORM",
        target_segment="VIP", budget_vnd=100000, funded_by="PLATFORM"), user=admin, db=db)
    assert campaign["status"] == "DRAFT" and "chưa gửi" in campaign["message"]
    support_policy = commercial_mis.create_crm_policy_draft(CRMPolicyDraftIn(policy_type="SUPPORT", policy_json={
        "response_minutes":{"URGENT":30,"HIGH":120,"NORMAL":1440,"LOW":2880},
        "business_hours":{"enabled":True,"weekdays":[0,1,2,3,4],"start":"09:00","end":"18:00","timezone":"Asia/Ho_Chi_Minh"}}),
        user=admin, db=db)
    assert support_policy["status"] == "DRAFT"
    commercial_mis.confirm_crm_policy(support_policy["id"], user=admin, db=db)
    due = commercial_mis._crm_sla_due(datetime(2026,11,30,7,30), 120,
        {"enabled":True,"weekdays":[0,1,2,3,4],"start":"09:00","end":"18:00"})
    assert due == datetime(2026,11,30,9,30)
    sla_ticket = commercial_mis.create_crm_ticket(CRMTicketCreate(category="GENERAL", subject="SLA test",
        description="Ticket có hạn phản hồi theo chính sách."), user=customer, db=db)
    assert sla_ticket["sla_due_at"] and sla_ticket["sla_status"] == "OPEN"
    ticket_row = db.get(commercial_mis.CRMSupportTicket, sla_ticket["id"])
    ticket_row.created_at -= timedelta(days=7)
    ticket_row.sla_due_at -= timedelta(days=7)
    db.commit()
    response = commercial_mis.admin_crm_ticket_action(ticket_row.id, CRMTicketAction(
        status="IN_PROGRESS", priority="URGENT", message="Phản hồi yêu cầu hỗ trợ."), user=admin, db=db)
    assert response["priority"] == "URGENT" and response["sla_status"] == "BREACHED"
    original_deadline = response["sla_due_at"]
    response = commercial_mis.admin_crm_ticket_action(ticket_row.id, CRMTicketAction(
        status="WAITING_CUSTOMER", priority="LOW", message="Đợi phản hồi của khách."), user=admin, db=db)
    assert response["priority"] == "LOW" and response["sla_due_at"] == original_deadline
    loyalty = commercial_mis.crm_customer_loyalty(user=customer, db=db)
    assert loyalty["balance_points"] == 0 and loyalty["policy_status"] == "NOT_ACTIVATED"
    loyalty_policy = commercial_mis.create_crm_policy_draft(CRMPolicyDraftIn(policy_type="LOYALTY", policy_json={
        "earn_vnd":10000,"earn_points":1,"redeem_vnd":100,"expiry_days":365,"max_redeem_percent":10}),
        user=admin, db=db)
    with pytest.raises(HTTPException) as unavailable_loyalty:
        commercial_mis.confirm_crm_policy(loyalty_policy["id"], user=admin, db=db)
    assert unavailable_loyalty.value.status_code == 409
