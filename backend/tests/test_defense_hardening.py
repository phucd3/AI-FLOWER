import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select

from app.api import routes
from app.api.inventory_costing import ReceiptIn
from app.api.seller_finance import BankDetails, beneficiary_details
from app.auth import current_user
from app.database import get_db
from app.models import Conversation, Message
from app.schemas import CheckoutIn, InventoryBatchIn, VoucherCreateIn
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


def test_valid_calendar_and_non_personal_fields_keep_their_contract():
    batch = InventoryBatchIn(batch_code="ABC-100 🌼", quantity=2, expires_at="2030-01-02", received_at="2030-01-01T09:00:00+07:00")
    assert batch.batch_code == "ABC-100 🌼" and batch.expires_at.isoformat() == "2030-01-02"
    voucher = VoucherCreateIn(code="FLOWER10", name="Ưu đãi 10 🌼", discount_type="FIXED", discount_value=10000,
                              starts_at="2030-01-01T09:00:00+07:00")
    assert voucher.starts_at.hour == 2 and voucher.name == "Ưu đãi 10 🌼"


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
