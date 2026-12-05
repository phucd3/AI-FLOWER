"""Exercise the pinned rollback Backend only inside the W06 restored TEST network."""
from json import dumps
import os
from pathlib import Path
import runpy
from unittest.mock import patch

from sqlalchemy import select, text

from app import main
from app.commercial_runtime import verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import Order
from app.services.payment_attempts import payos_attempt
from app.services.payos import sign_data
history=runpy.run_path(str(Path(__file__).with_name("commercial_history_rehearsal.py")))
request,serving,verify_media=(history[name] for name in ("request","serving","verify_media"))


def exercise():
    verify_provenance(engine, "TEST")
    assert not settings.commercial_public_checkout_enabled and not settings.commercial_public_payos_enabled
    recovery = settings.recovery_mode
    demo = settings.demo_read_only
    accept_fixture = os.environ.get("W06_MOCK_RECEIPT") == "true"
    if not (recovery or demo or accept_fixture):
        raise RuntimeError("W06 requires a bounded probe")
    if recovery or demo:
        with patch.object(main,"SessionLocal",side_effect=AssertionError("Delivery worker touched DB under freeze")):
            main._expire_driver_offers()
            main._cleanup_location_history()
    verify_media()
    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.order_code=="TEST-HISTORY-PAYOS"))
        attempt = payos_attempt(db,order.id)
        before_balance = db.scalar(text("SELECT coalesce(sum(balance),0) FROM public.wallets"))
    data = dict(orderCode=int(attempt["reference"]),amount=1100,currency="VND",paymentLinkId="e"*32,
                code="00",reference="W06-mock-late")
    body = {"code":"00","success":True,"data":data,
            "signature":sign_data(settings.payos_checksum_key.get_secret_value(),data)}
    headers = {"Host":"pilot.flower.test","Origin":"https://pilot.flower.test","Content-Type":"application/json",
               "X-Commercial-Proxy-Key":settings.commercial_proxy_secret.get_secret_value(),
               "X-Academic-Client-IP":"192.0.2.11"}
    with serving():
        assert request("/health")[0]==200
        expected_ready = 503 if recovery else 200
        assert request("/ready")[0]==expected_ready
        for _ in range(2):
            status,callback_headers=request("/api/v1/payments/payos/webhook",dumps(body).encode(),headers)
            assert status==(204 if accept_fixture else 503), f"w06_callback_http={status}"
            if not accept_fixture:
                assert callback_headers["Retry-After"]=="60"
        if demo or recovery:
            status,_=request("/api/v1/orders/checkout",b"{}",headers)
            assert status==(403 if demo else 503), f"w06_checkout_http={status}"
        if demo:
            assert request("/api/v1/storefront-mode",headers=headers)[0]==200
            for role in ("CUSTOMER","SELLER","DRIVER","ADMIN"):
                login={"username":role.lower()+"@example.org","password":os.environ[f"FIXTURE_{role}_PASSWORD"]}
                status, issued=request("/api/v1/auth/login",dumps(login).encode(),headers)
                assert status==204, f"w06_login_{role}_http={status}"
                assert request("/api/v1/auth/me",headers={**headers,"Cookie":issued["Set-Cookie"].split(";",1)[0]})[0]==200
    with SessionLocal() as db:
        receipts=db.scalar(text("""SELECT count(*) FROM public.external_payment_receipts
                                 WHERE transaction_id='W06-mock-late' AND disposition='REVIEW' AND amount_vnd=1100"""))
        expected = 1 if accept_fixture or os.environ.get("W06_EXPECT_RECEIPT")=="true" else None
        if expected is not None:
            assert receipts==expected
        assert db.scalar(text("SELECT coalesce(sum(balance),0) FROM public.wallets"))==before_balance
