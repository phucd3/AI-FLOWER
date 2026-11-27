"""Run the production storefront and FastAPI on one disposable loopback origin."""
import asyncio
import base64
import contextlib
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile

FRONTEND = Path(__file__).resolve().parents[1]
BACKEND = FRONTEND.parent / "backend"


def seed(database, password, checkout=False, seller_finance=False):
    from app.auth import hash_password
    from app.database import engine, SessionLocal
    from app.models import Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverProfile, Order, OrderItem, Payment, Seller, SellerOrder, Shop, User
    from app.services.wallet_service import pay_with_wallet
    from app.api.routes import _MEDIA_DIR
    from PIL import Image
    from sqlalchemy import text
    from seed_demo_disposable import seed_disposable_demo

    assert engine.url.get_backend_name() == "sqlite" and Path(engine.url.database) == database
    assert not database.exists()
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        seed_disposable_demo()
    with SessionLocal.begin() as db:
        hashed = hash_password(password)
        for account in db.query(User):
            account.password_hash = hashed
            account.email = account.role.lower() + "@example.com"
        if checkout:
            from customer_checkout import add_checkout_fixture
            add_checkout_fixture(db)
            db.flush()
            assert not db.execute(text("PRAGMA foreign_key_check")).all()
            return
        db.add(User(id=5, full_name="Other Seller", role="SELLER", email="other@example.com", password_hash=hashed))
        db.add(User(id=6, full_name="Return Driver", role="DRIVER", email="return-driver@example.com", password_hash=hashed))
        db.add(User(id=7, full_name="Second Administrator", role="ADMIN", email="second-admin@example.com", password_hash=hashed))
        db.flush()
        db.add(DriverProfile(id=2, user_id=6, full_name="Return Driver", phone="00002", status="BUSY"))
        db.add(Seller(id=2, user_id=5, business_name="Other Seller", verification_status="VERIFIED"))
        db.flush()
        db.add(Shop(id=2, seller_id=2, name="Other Shop", city="Sample"))
        for order_id, driver_id in [(72, 1), (73, 2), (74, 2)]:
            prepaid = order_id == 74
            payment_state = "PAID" if prepaid else "PENDING"
            job_state = "FAILED" if prepaid else "ARRIVED_AT_SHOP"
            db.add(Order(id=order_id, customer_id=1, total_amount=100, subtotal=90, delivery_fee=10,
                         shipping_address="Sample", recipient_name="Customer", recipient_phone="000",
                         requested_delivery_date=date.today(), status="FAILED" if prepaid else "DELIVERING", payment_status=payment_state))
            db.flush()
            db.add(Payment(order_id=order_id, method="WALLET" if prepaid else "COD", amount=100, status=payment_state))
            db.add(SellerOrder(id=order_id, order_id=order_id, shop_id=1, seller_id=1, subtotal=90, status="FAILED" if prepaid else "READY"))
            db.flush()
            db.add(Delivery(id=order_id, seller_order_id=order_id, shop_id=1, recipient_name="Customer", recipient_phone="000",
                            address="Sample", delivery_date=date.today(), time_slot="10:00-11:00", delivery_fee=10, status=job_state))
            db.flush()
            db.add(DeliveryJob(id=order_id, driver_id=driver_id, delivery_id=order_id, status=job_state))
        sla_start = datetime.utcnow()
        db.add(Order(id=75, customer_id=1, total_amount=100, subtotal=100, delivery_fee=6,
                     delivery_type="STANDARD", confirmed_at=sla_start, status="CONFIRMED",
                     shipping_address="Sample", recipient_name="Customer", recipient_phone="000",
                     requested_delivery_date=date.today()))
        db.flush()
        db.add(SellerOrder(id=75, order_id=75, shop_id=1, seller_id=1, subtotal=100, status="CONFIRMED"))
        db.flush()
        db.add(Delivery(id=75, seller_order_id=75, shop_id=1, recipient_name="Customer", recipient_phone="000",
                        address="Sample", delivery_date=date.today(), time_slot="10:00-11:00", delivery_fee=6,
                        delivery_type="STANDARD", sla_started_at=sla_start,
                        sla_deadline_at=sla_start + timedelta(minutes=120), status="DRIVER_ASSIGNED"))
        db.flush()
        db.add(DeliveryJob(id=75, delivery_id=75, driver_id=1, status="DRIVER_ASSIGNED",
                           route_eta_minutes=38, route_eta_at=sla_start + timedelta(minutes=38)))
        db.flush()
        db.add(OrderItem(id=72, order_id=72, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                         product_name="Bó Hoa Hồng Đỏ Ecuador", variant_name="Gói thử", quantity=1, unit_price=90, line_total=90))
        pay_with_wallet(db, 1, Decimal("100"), 74)
        image = _MEDIA_DIR / "wallet-return.png"
        Image.new("RGB", (2, 2), "blue").save(image)
        photo = DeliveryPhoto(delivery_job_id=74, driver_id=2, file_path=str(image), original_filename=image.name,
                              content_type="image/png", file_size_bytes=image.stat().st_size)
        db.add(photo)
        db.flush()
        db.add(DeliveryEvent(delivery_job_id=74, delivery_id=74, event_type="PHOTO_UPLOADED", to_status="RETURN_PENDING",
                             metadata_json={"photo_id": photo.id, "phase": "RETURN_TO_SHOP"}))
        db.flush()
        if seller_finance:
            now = datetime.utcnow()
            db.add(Order(id=76, customer_id=1, total_amount=100000, subtotal=90000, delivery_fee=10000,
                         requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID",
                         shipping_address="Fixture", recipient_name="Customer", recipient_phone="000"))
            db.flush()
            pay_with_wallet(db, 1, Decimal("100000"), 76)
            db.add(Payment(order_id=76, amount=100000, method="WALLET", status="PAID",
                           paid_at=now, transaction_code="fixture-revenue-checkout"))
            db.add(SellerOrder(id=76, order_id=76, seller_id=1, shop_id=1, subtotal=90000,
                               commission_amount=5000, seller_payout=85000, status="DELIVERED"))
            db.flush()
            db.add(Delivery(id=76, seller_order_id=76, shop_id=1, recipient_name="Customer", recipient_phone="000",
                            address="Fixture", delivery_date=date.today(), time_slot="10:00-11:00",
                            delivery_fee=10000, status="DELIVERED"))
            db.flush()
            db.add(DeliveryJob(delivery_id=76, status="DELIVERED", delivered_at=now))
            db.flush()
        assert not db.execute(text("PRAGMA foreign_key_check")).all()


def prepare(work, checkout=False, seller_finance=False):
    from app.main import app
    from app.database import engine
    from fastapi.responses import FileResponse
    from starlette.staticfiles import StaticFiles

    from app.api.routes import _MEDIA_DIR
    assert _MEDIA_DIR.resolve().is_relative_to(work)
    database = work / "browser.sqlite"
    password = secrets.token_urlsafe(24)
    seed(database, password, checkout=checkout, seller_finance=seller_finance)
    dist = work / "dist"
    runner = str(FRONTEND / "e2e" / "cod.mjs")
    subprocess.run(["node", runner, "build", str(dist)], check=True)
    if checkout:
        runner = str(FRONTEND / "e2e" / "checkout.mjs")
    elif seller_finance:
        runner = str(FRONTEND / "e2e" / "seller-finance.mjs")
    if sys.argv[1:] == ["--prepare-only"]:
        engine.dispose()
        print("PASS disposable fixture, foreign keys and production build")
        return

    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="built-assets")

    @app.get("/{route:path}", include_in_schema=False)
    def index(route: str):
        candidate = (dist / route).resolve()
        if candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")

    # A production reverse proxy serves the storefront at the root, while the
    # API's own root is a JSON service descriptor. Route "/" to the built page.
    root_app = StaticFiles(directory=dist, html=True)

    async def same_origin(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/":
            await root_app(scope, receive, send)
        else:
            await app(scope, receive, send)

    return same_origin, runner, password


async def run(same_origin, runner, password):
    import uvicorn
    from app.database import SessionLocal, engine
    from app.models import DeliveryEvent, DeliveryJob, Order, Payment, Review, WalletTransaction
    from app.services.cod_service import job_cod
    from app.services.receipt_service import job_handoffs

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(same_origin, log_level="error", access_log=False,
                                              timeout_keep_alive=1, timeout_graceful_shutdown=5))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("API stopped before startup")
                    await asyncio.sleep(0.05)
            result = await asyncio.to_thread(
                subprocess.run, ["node", runner, "check", origin],
                input=json.dumps({"password": password}), text=True, timeout=300,
            )
            result.check_returncode()
            if runner.endswith("seller-finance.mjs"):
                from app.models import SellerSettlement, SellerWithdrawal
                from app.services.seller_finance_service import SELLER_MOVEMENTS

                with SessionLocal() as db:
                    assert db.get(SellerSettlement, 76).credit == Decimal("85000")
                    assert db.query(SellerWithdrawal).one().status == "PAID"
                    assert db.query(WalletTransaction).filter(WalletTransaction.tx_type.in_(SELLER_MOVEMENTS)).count() == 3
                print("PASS persisted one settlement, one hold and one confirmed manual payout")
                return
            if runner.endswith("checkout.mjs"):
                from customer_checkout import verify_checkout
                verify_checkout()
                return
            with SessionLocal() as db:
                assert db.get(Order, 72).payment_status == "PAID"
                assert db.query(Payment).filter_by(order_id=72).one().status == "PAID"
                for kind, count in {"COD_DRIVER_ADVANCE": 2, "COD_SELLER_ADVANCE_RECEIPT": 2,
                                    "COD_COLLECTION_REPORTED": 1, "COD_COLLECTION_REVIEWED": 5}.items():
                    assert db.query(DeliveryEvent).filter_by(event_type=kind, delivery_job_id=72).count() == count
                returned_job = db.get(DeliveryJob, 73)
                assert returned_job.status == "FAILED"
                assert job_cod(returned_job)["return_confirmed"]
                assert db.query(Payment).filter_by(order_id=73).one().status == "PENDING"
                credit = db.query(WalletTransaction).filter_by(tx_type="REFUND").one()
                debit = db.query(WalletTransaction).filter_by(tx_type="PAYMENT", reference_id="74").one()
                assert credit.reference_id == "order:74:delivery:74" and credit.amount == debit.amount == Decimal("100")
                assert credit.balance_after == debit.balance_after + credit.amount
                assert db.query(Payment).filter_by(order_id=74).one().status == "REFUNDED"
                handoff, = job_handoffs(db, 72).values()
                assert handoff["status"] == "VERIFIED" and handoff["verified_quantity"] == 1
                correction, rejected = handoff["corrections"]
                assert correction["status"] == "APPROVED" and handoff["effective_at"] == correction["handoff_at"]
                assert correction["actor_id"] != correction["decision"]["actor_id"]
                assert rejected["actor_id"] == handoff["actor_id"] and rejected["status"] == "REJECTED"
                assert db.query(DeliveryEvent).filter_by(delivery_job_id=72, event_type="RECEIPT_BUYER_NOTICE").count() == 1
                review = db.query(Review).filter_by(order_id=72, product_id=1).one()
                assert review.rating == 5 and len(review.images) == 1
            print("PASS persisted COD payment, unpaid return and a single wallet refund against prepaid debit")
        finally:
            print(f"Stopping API ({len(server.server_state.connections)} connections, {len(server.server_state.tasks)} tasks)")
            server.should_exit = True
            await asyncio.wait_for(serving, timeout=15)
            engine.dispose()


def main():
    from shutil import which
    if which("node") is None:
        raise RuntimeError("Node is required")
    if sys.argv[1:] not in ([], ["--prepare-only"], ["--checkout"], ["--seller-finance"]):
        raise SystemExit("Use --checkout, --seller-finance, --prepare-only, or no arguments")
    checkout = sys.argv[1:] == ["--checkout"]
    seller_finance = sys.argv[1:] == ["--seller-finance"]
    start = Path.cwd()
    scratch = FRONTEND.parent / ".tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="flower-browser-", dir=scratch) as directory:
        work = Path(directory).resolve()
        os.chdir(work)
        try:
            allowed = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE",
                       "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMSPEC",
                       "PATHEXT", "PLAYWRIGHT_MODULE", "BROWSER_EXECUTABLE"}
            for key in list(os.environ):
                if key.upper() not in allowed:
                    del os.environ[key]
            os.environ.update(APP_ENV="browser-test", DATABASE_URL=f"sqlite:///{(work / 'browser.sqlite').as_posix()}",
                              MEDIA_ROOT=str(work / "media"))
            if checkout:
                os.environ.update(APP_ENV="demo", ROAD_DISTANCE_PROVIDER="simulated_demo")
            if seller_finance:
                os.environ.update(SELLER_FINANCE_ENABLED="true",
                                  SELLER_BANK_ENCRYPTION_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"))
            for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET"):
                os.environ[key] = secrets.token_urlsafe(48)
            sys.path.insert(0, str(BACKEND))
            prepared = prepare(work, checkout, seller_finance)
            if prepared is not None:
                # Windows asyncio creates a loopback socketpair for every loop.
                # Check connectivity with a bounded timeout before constructing it.
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", 0))
                    probe.listen(1)
                    with socket.create_connection(probe.getsockname(), timeout=3):
                        pass
                if sys.platform == "win32":
                    # The Proactor transport calls socket.shutdown before detaching
                    # from its server. Chromium resetting a socket in the offline
                    # test can raise WSAECONNRESET there and strand wait_closed().
                    # Our server uses TCP only; subprocesses run on a normal thread.
                    asyncio.run(run(*prepared), loop_factory=asyncio.SelectorEventLoop)
                else:
                    asyncio.run(run(*prepared))
        finally:
            if "app.database" in sys.modules:
                sys.modules["app.database"].engine.dispose()
            os.chdir(start)


if __name__ == "__main__":
    main()
