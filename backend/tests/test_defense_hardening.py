from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select

from app.api import routes
from app.api.inventory_costing import ReceiptIn
from app.api.seller_finance import BankDetails, beneficiary_details
from app.auth import current_user
from app.database import get_db
from app.models import Conversation, Message, Voucher
from app.schemas import CheckoutIn, InventoryBatchIn, ProductCreateIn, ReceiptAmount, VoucherCreateIn, WalletTopupIn
from app.services.product_chat_policy import violates, violates_with_history
from test_full_demo_acceptance import demo_db


@pytest.mark.parametrize("value", [
    "Hoa ngọc lan còn 12 cành không?", "Mẫu Hoa 99, SKU NL0901234567", "Cỡ 30 x 50 cm, giá 350.000đ",
    "Bó một, hai, ba bông tùy mẫu", "Giao 08:30 ngày 07/12/2026", "Giá 0.100 triệu, 12 cành 0.5 m",
])
def test_product_chat_accepts_ordinary_details(value):
    assert not violates(value)


@pytest.mark.parametrize("value", [
    "Số 090-123-4567", "０９０／１２３／４５６７", "۰۹۰ ۱۲۳ ۴۵۶۷", "09\u200b01234567",
    "không chín bar hai một tư năm sáu bảy tám", "Call 0chín 0 một hai ba tư năm sáu bảy",
    "+84 90 123 4567", "09(01)23 4567", "qa (a còng) ví dụ (chấm) com",
    "viết qa [at] example (dot) org", "z . a . l . o mình", "nhắn @test_channel",
    "https : / / example.com", "t.me/example", "s t k 12345678", "chuyển tiền trực tiếp cho shop",
    "Nhà tôi ở ngõ 5", "chốt ngoài hệ thống",
])
def test_product_chat_rejects_contact_and_direct_payment(value):
    assert violates(value)


def test_chat_fragment_scope_and_window_in_local_policy():
    assert violates_with_history("4 5 6 7", ["một hai ba", "０９０"])
    assert not violates_with_history("4567", ["12 cành", "090123"])
    assert not violates_with_history("18:30", ["350000"])
    assert violates_with_history("example (chấm) org", ["a còng", "fixture"])


def test_chat_write_api_checks_note_history_role_and_leaves_no_blocked_message(demo_db):
    db, users = demo_db["db"], demo_db["users"]
    conv = Conversation(customer_id=users["customer"].id, shop_id=1)
    db.add(conv)
    db.commit()
    api = FastAPI()
    for suffix, handler in (("messages", routes.send_conversation_message), ("product", routes.share_product_in_conversation),
                            ("quote", routes.create_product_quote)):
        api.post("/chat/{conversation_id}/" + suffix, status_code=201)(handler)
    actor = users["customer"]
    api.dependency_overrides[current_user] = lambda: actor

    def test_session():
        try:
            yield db
        finally:
            db.rollback()

    api.dependency_overrides[get_db] = test_session
    draft = {"product_id": 1, "variant_id": 1}
    base = f"/chat/{conv.id}"
    with TestClient(api) as client:
        assert client.post(base + "/messages", json={"content": "090 123"}).status_code == 201
        actor = users["seller"]
        assert client.post(base + "/product", json={**draft, "note": "4567"}).status_code == 201
        assert client.post(base + "/quote", json={**draft, "unit_price": 150000, "note": "z . a . l . o"}).json()["detail"]["code"] == "CHAT_OFF_PLATFORM"
        actor = users["customer"]
        blocked = client.post(base + "/product", json={**draft, "note": "4 năm sáu bảy"})
        assert blocked.status_code == 400 and blocked.json()["detail"]["code"] == "CHAT_OFF_PLATFORM"
        assert "4567" not in blocked.text
        invisible = client.post(base + "/messages", json={"content": "\u200b"})
        assert invisible.status_code == 400 and invisible.json()["detail"]["code"] == "CHAT_EMPTY_MESSAGE"
        assert client.post(base + "/messages", json={"content": "Hoa ngọc lan còn không?"}).status_code == 201
        assert client.post(base + "/product", json={**draft, "note": ""}).status_code == 201
        actor = users["admin"]
        assert client.post(base + "/messages", json={"content": "Hoa ngọc lan"}).status_code == 403
    assert db.scalar(select(func.count(Message.id)).where(Message.conversation_id == conv.id)) == 4


@pytest.mark.parametrize("value", [1893456000, "1893456000", 1.5, False, {}, "2030-13-01", "2030-02-30"])
def test_calendar_writes_do_not_coerce_numeric_epochs_or_invalid_dates(value):
    with pytest.raises(ValidationError):
        CheckoutIn(recipient_name="Nguyễn An", recipient_phone="0900000000", shipping_address="Fixture address",
                   requested_delivery_date=value)
    with pytest.raises(ValidationError):
        InventoryBatchIn(batch_code="ABC-100", quantity=2, expires_at=value)
    with pytest.raises(ValidationError):
        VoucherCreateIn(code="FLOWER10", name="Ưu đãi", discount_type="FIXED", discount_value=10000, starts_at=value)
    with pytest.raises(ValidationError):
        ReceiptIn(variant_id=1, supplier_id=1, code="BATCH", quantity=2, unit_cost=1000, received_on=value,
                  policy="FEFO", evidence="TEST receipt")


@pytest.mark.parametrize("endpoint", [
    "/drivers/jobs/1/cod-advance",
    "/drivers/jobs/1/cod-collection",
    "/drivers/jobs/1/cod-advance-return-confirm",
    "/seller/orders/1/cod-collection/report",
    "/seller/orders/1/cod-advance-return",
])
def test_cod_multipart_rejects_noncanonical_amounts_before_accessing_order(endpoint):
    test_app = FastAPI()
    test_app.include_router(routes.router)
    test_app.dependency_overrides[current_user] = lambda: SimpleNamespace(role="SELLER")
    test_app.dependency_overrides[get_db] = lambda: None
    with TestClient(test_app) as client:
        for amount in ("1e3", "-1", "NaN", "Infinity", "10.123", "1,0"):
            response = client.post(endpoint, data={"amount": amount, "outcome": "COLLECTED", "reason_code": "PARTIAL_AMOUNT"},
                                   files={"evidence_file": ("fixture.png", b"metadata only", "image/png")})
            assert response.status_code == 422
            assert any(row["loc"] == ["body", "amount"] for row in response.json()["detail"])
    assert TypeAdapter(ReceiptAmount).validate_python("42.75") == Decimal("42.75")


def test_valid_calendar_and_non_personal_fields_keep_their_contract():
    batch = InventoryBatchIn(batch_code="ABC-100 🌼", quantity=2, expires_at="2030-01-02", received_at="2030-01-01T09:00:00+07:00")
    assert batch.batch_code == "ABC-100 🌼" and batch.expires_at.isoformat() == "2030-01-02"
    voucher = VoucherCreateIn(code="FLOWER10", name="Ưu đãi 10 🌼", discount_type="FIXED", discount_value=10000,
                              starts_at="2030-01-01T09:00:00+07:00")
    assert voucher.starts_at.hour == 2 and voucher.name == "Ưu đãi 10 🌼"


def test_voucher_schedule_boundary_and_order_use_vietnam_time():
    voucher = dict(code="FLOWER10", name="Ưu đãi", discount_type="PERCENTAGE", discount_value="12.70")
    value = VoucherCreateIn(**voucher, starts_at="2000-01-01T00:00:00+07:00", ends_at="2100-12-31T16:59:59Z")
    assert value.discount_value == Decimal("12.70")
    assert value.starts_at == datetime(1999, 12, 31, 17)
    assert value.ends_at == datetime(2100, 12, 31, 16, 59, 59)
    for starts_at in ("1999-12-31T16:59:59Z", "2100-12-31T17:00:00Z", "0001-01-01T00:00:00+07:00",
                      "9999-12-31T00:00:00+07:00", "2001-02-29T00:00:00+07:00", "2027-01-01"):
        with pytest.raises(ValidationError):
            VoucherCreateIn(**voucher, starts_at=starts_at)
    with pytest.raises(ValidationError):
        VoucherCreateIn(**voucher, starts_at="2028-02-29T01:00:00+07:00", ends_at="2028-02-28T18:00:00Z")


def test_voucher_post_rejects_invalid_decimal_vnd_count_and_dates(demo_db, monkeypatch):
    db, users = demo_db["db"], demo_db["users"]
    monkeypatch.setattr(routes.settings, "app_env", "integration-test")
    api = FastAPI()
    api.post("/vouchers", status_code=201)(routes.create_voucher)
    api.dependency_overrides[current_user] = lambda: users["seller"]
    api.dependency_overrides[get_db] = lambda: db
    valid = {"code": "AUDIT-FORM", "name": "Ưu đãi 10 🌼", "discount_type": "FIXED", "discount_value": 1000,
             "scope": "SHOP", "shop_id": 1, "usage_limit": 2}
    with TestClient(api) as client:
        for invalid in ({"discount_value": "1000.75"}, {"discount_value": "1000.00"}, {"min_subtotal": "1.99"},
                        {"max_discount": "1.99"}, {"discount_value": " 1000 "}, {"discount_value": "1E3"},
                        {"discount_value": "NaN"}, {"usage_limit": "2"}, {"usage_limit": True},
                        {"per_customer_limit": 3}, {"ends_at": 1893456000},
                        {"discount_type": "PERCENTAGE", "discount_value": 7.29},
                        {"discount_type": "PERCENTAGE", "discount_value": "7.291"}):
            assert client.post("/vouchers", json=valid | invalid).status_code == 422
        assert db.scalar(select(func.count(Voucher.id))) == 0
        for written in (valid, valid | {"code": "AUDIT-PERCENT", "discount_type": "PERCENTAGE", "discount_value": "7.29"}):
            assert client.post("/vouchers", json=written).status_code == 201
    assert db.scalar(select(func.count(Voucher.id))) == 2


def test_product_writes_in_all_profiles_preserve_only_unchanged_legacy_prices(monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "integration-test")
    valid = {"name": "Hoa mới", "base_price": "100000", "variants": [{"name": "Cỡ lớn", "price": "100000"}],
             "options": [{"name": "Thiệp", "price": "0"}]}
    routes._validate_product_edit(None, ProductCreateIn(**valid), {}, {})
    for invalid in ({"base_price": "100000.01"}, {"variants": [{"name": "Cỡ lớn", "price": "100000.00"}]},
                    {"options": [{"name": "Thiệp", "price": "0.01"}]}):
        with pytest.raises(HTTPException) as rejected:
            routes._validate_product_edit(None, ProductCreateIn(**(valid | invalid)), {}, {})
        assert rejected.value.status_code == 422
    historical_payload = ProductCreateIn(**(valid | {"base_price": "99999.99"}))
    routes._validate_product_edit(None, historical_payload, {}, {}, SimpleNamespace(base_price=Decimal("99999.99")))
    for invalid in ("1e3", "100000\n", 100000.0):
        with pytest.raises(ValidationError):
            ProductCreateIn(**(valid | {"base_price": invalid}))


def test_wallet_topup_post_schema_rejects_non_canonical_amounts():
    for invalid in ("1e3", "NaN", " 123 ", 100000.0, True):
        with pytest.raises(ValidationError):
            WalletTopupIn(amount=invalid)
    assert WalletTopupIn(amount=100000).amount == Decimal("100000")


@pytest.mark.parametrize("holder", ["...", "  -  ", "Tên 123", "Tên🌼", "Tên\nhợp lệ"])
def test_new_bank_beneficiary_rejects_invalid_names_without_echoing_details(holder):
    with pytest.raises(HTTPException) as rejected:
        beneficiary_details(BankDetails(bank_code="TEST", account_number="123456", account_holder=holder))
    assert rejected.value.status_code == 422 and "123456" not in rejected.value.detail


def test_bank_beneficiary_accepts_unicode_and_keeps_legacy_comparison():
    precomposed = BankDetails(bank_code="TEST", account_number="123456", account_holder="Nguyễn An")
    decomposed = precomposed.model_copy(update={"account_holder": type(precomposed.account_holder)("Nguye\u0302\u0303n An")})
    assert beneficiary_details(precomposed) == beneficiary_details(decomposed)
    legacy = BankDetails(bank_code="TEST", account_number="123456", account_holder="...")
    assert beneficiary_details(legacy, existing=True)[0] == "3456"
