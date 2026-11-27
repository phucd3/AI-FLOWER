"""Run COD/refund acceptance on a new SQLite database. Use --network for two API processes."""
import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from io import BytesIO
import logging
import multiprocessing
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading

BACKEND = Path(__file__).resolve().parents[1]
API = "/api/v1"
ROLES = ("CUSTOMER", "SELLER", "ADMIN", "DRIVER", "SELLER", "DRIVER")


def seed(work):
    from PIL import Image
    from app.auth import create_token
    from app.database import Base, SessionLocal, engine
    from app.models import (
        Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverProfile, Order,
        Payment, Seller, SellerOrder, Shop, User,
    )
    database = work / "finance.sqlite"
    assert engine.url.get_backend_name() == "sqlite" and Path(engine.url.database) == database
    assert not database.exists()
    Base.metadata.create_all(engine)
    return_photo = work / "media" / "delivery_photos" / "return.png"
    Image.new("RGB", (2, 2), "blue").save(return_photo)
    with SessionLocal.begin() as db:
        users = [User(id=index, role=role, full_name=f"Fixture {index}",
                      email=f"fixture{index}@example.com", password_hash="unused")
                 for index, role in enumerate(ROLES, 1)]
        db.add_all(users)
        db.flush()
        tokens = {user.id: {"Authorization": "Bearer " + create_token(user)} for user in users}
        for shop_id, user_id in ((1, 2), (2, 5)):
            seller = Seller(id=shop_id, user_id=user_id, business_name=f"Fixture {shop_id}")
            db.add(Shop(id=shop_id, seller=seller, name=f"Shop {shop_id}", city="Sample"))
        for driver_id, user_id in ((1, 4), (2, 6)):
            db.add(DriverProfile(id=driver_id, user_id=user_id, full_name="Driver", phone=f"test{user_id}"))
        db.flush()
        # Rows are ordered by test scenario; 20 intentionally has two 600 allocations against 1000 paid.
        for order_id, method, total in [(10, "COD", 200), (20, "WALLET", 1000), (30, "WALLET", 100),
                                        (40, "COD", 100), (50, "WALLET", 100), (60, "WALLET", 100),
                                        (70, "COD", 200), (80, "COD", 200), (90, "COD", 200),
                                        (100, "COD", 100), (110, "COD", 100), (120, "COD", 100)]:
            status = "PAID" if method == "WALLET" else "PENDING"
            order = Order(id=order_id, customer_id=1, subtotal=total, total_amount=total,
                          shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
                          requested_delivery_date=date.today(), payment_status=status)
            order.payment = Payment(method=method, amount=total, status=status)
            db.add(order)
        db.flush()
        for parcel_id, order_id, shop, amount, state in [
                (10, 10, 1, 100, "ARRIVED_AT_SHOP"), (11, 10, 2, 100, "DELIVERED"),
                (20, 20, 1, 600, "FAILED"), (21, 20, 2, 600, "FAILED"),
                (30, 30, 1, 100, "FAILED"), (40, 40, 1, 100, "FAILED"),
                (50, 50, 1, 100, "RETURN_PENDING"), (60, 60, 1, 100, "FAILED"),
                (70, 70, 1, 100, "DELIVERED"), (71, 70, 2, 100, "ARRIVED_AT_SHOP"),
                (80, 80, 1, 100, "DELIVERED"), (81, 80, 2, 100, "ARRIVED_AT_SHOP"),
                (90, 90, 1, 100, "FAILED"), (91, 90, 2, 100, "DELIVERED"),
                (100, 100, 1, 100, "ARRIVED_AT_SHOP"), (110, 110, 1, 100, "ARRIVED_AT_SHOP"),
                (120, 120, 1, 100, "ARRIVED_AT_SHOP")]:
            parcel = SellerOrder(id=parcel_id, order_id=order_id, shop_id=shop, seller_id=shop,
                                 subtotal=amount - 10, status=state)
            delivery = Delivery(id=parcel_id, seller_order=parcel, shop_id=shop, recipient_name="Fixture",
                                recipient_phone="000", address="Fixture", delivery_date=date.today(),
                                time_slot="10:00-11:00", delivery_fee=10, status=state)
            job = DeliveryJob(id=parcel_id, delivery=delivery, driver_id=1, status=state)
            db.add(job)
            db.flush()
            if parcel_id in {20, 21, 30, 40, 90, 120}:
                photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=1, file_path=str(return_photo),
                                      original_filename="return.png", content_type="image/png",
                                      file_size_bytes=return_photo.stat().st_size)
                db.add(photo)
                db.flush()
                db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, actor_user_id=4,
                                     event_type="PHOTO_UPLOADED", to_status="RETURN_PENDING",
                                     metadata_json={"photo_id": photo.id, "phase": "RETURN_TO_SHOP"}))
        # A historical collected report predating the driver/advance split.
        legacy = DeliveryEvent(delivery_id=90, delivery_job_id=90, actor_user_id=2,
                               event_type="COD_COLLECTION_REPORTED", to_status="FAILED",
                               metadata_json={"seller_order_id": 90, "amount": "60", "outcome": "COLLECTED"})
        db.add(legacy)
        db.flush()
        db.add(DeliveryEvent(delivery_id=90, delivery_job_id=90, actor_user_id=3,
                             event_type="COD_COLLECTION_REVIEWED", to_status="FAILED",
                             metadata_json={"report_event_id": legacy.id, "approved": True}))
        historical = db.get(Order, 90)
        historical.payment_status = historical.payment.status = "PARTIALLY_PAID"
    return tokens


def serve(pipe):
    """Serve on the bound socket. A parent-owned pipe controls graceful shutdown."""
    import uvicorn
    from app.main import app
    logging.disable(logging.CRITICAL)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False))

        def control():
            pipe.send(listener.getsockname()[1])
            try:
                pipe.recv()
            except EOFError:
                pass
            server.should_exit = True

        thread = threading.Thread(target=control, daemon=True)
        thread.start()
        server.run(sockets=[listener])


@contextmanager
def api_process():
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=serve, args=(child,))
    process.start()
    child.close()
    try:
        if not parent.poll(30):
            raise RuntimeError("Timed out starting disposable API")
        yield f"http://127.0.0.1:{parent.recv()}"
    finally:
        try:
            parent.send("stop")
        except (BrokenPipeError, EOFError, OSError):
            pass
        parent.close()
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(5)
        if process.is_alive():
            raise RuntimeError("Disposable API process did not stop")
        status = process.exitcode
        process.close()
        if status != 0:
            raise RuntimeError(f"Disposable API exited with status {status}")


async def run_checks(first, second, tokens):
    from PIL import Image
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.models import DeliveryEvent, DeliveryJob, Order, Payment, Wallet, WalletTransaction
    image = BytesIO()
    Image.new("RGB", (2, 2), "green").save(image, format="PNG")
    png = image.getvalue()
    reports = API + "/admin/cod-collection/reports"
    seller_path = API + "/seller/orders/10/cod-collection/report"
    seller_fields = {"outcome": "COLLECTED", "reason_code": "FULL_AMOUNT_COLLECTED", "amount": "90"}

    async def request(client, method, path, actor, status, **kwargs):
        response = await client.request(method, path, headers=tokens.get(actor, {}), **kwargs)
        assert response.status_code == status, (method, path, response.status_code, status)
        if status >= 400 and status != 500:
            assert "detail" in response.json()
        return response

    async def upload(path, actor, status, fields, proof=png):
        return await request(first, "POST", path, actor, status, data=fields,
                             files={"evidence_file": ("proof.png", proof, "image/png")})

    async def review(report_id, approve, status=200):
        result = await request(second, "POST", f"{reports}/{report_id}/review", 3, status,
                               json={"approved": approve, "reason": "Fixture review decision"})
        return result.json()

    assert (await request(first, "GET", reports, None, 401)).headers["www-authenticate"] == "Bearer"
    own = (await request(first, "GET", API + "/seller/orders", 2, 200)).json()
    assert 10 in {item["id"] for item in own} and 11 not in {item["id"] for item in own}
    for actor in (1, 4):
        await upload(seller_path, actor, 403, seller_fields)
    await upload(seller_path, 5, 404, seller_fields)
    await upload(seller_path, 2, 422, {**seller_fields, "amount": "100"})
    await upload(seller_path, 2, 422, seller_fields, b"unrecognized image")
    await upload(seller_path, 2, 422, seller_fields, bytes(10 * 1024 * 1024 + 1))
    advance_path = API + "/drivers/jobs/10/cod-advance"
    await upload(advance_path, 6, 404, {"amount": "90"})
    await upload(advance_path, 4, 422, {"amount": "100"})
    advance = (await upload(advance_path, 4, 201, {"amount": "90"})).json()["report_id"]
    assert (await review(advance, True))["payment_status"] == "PENDING"
    for path, actor in ((API + "/seller/orders/10/delivery/cancel", 2), (API + "/orders/10/cancel", 1)):
        await request(second, "POST", path, actor, 409)
    receipt = (await upload(seller_path, 2, 201, seller_fields)).json()["report_id"]
    evidence = f"{reports}/{receipt}/evidence"
    for actor in (1, 2, 4):
        await request(first, "GET", reports, actor, 403)
        await request(first, "GET", evidence, actor, 403)
        await request(first, "POST", f"{reports}/{receipt}/review", actor, 403,
                      json={"approved": True, "reason": "Fixture decision"})
    photo = await request(first, "GET", evidence, 3, 200)
    assert photo.content == png and photo.headers["content-type"] == "image/png"
    assert photo.headers["x-content-type-options"] == "nosniff"
    await request(first, "POST", f"{reports}/{receipt}/review", 3, 422,
                  json={"approved": False, "reason": "     "})
    assert (await review(receipt, False))["payment_status"] == "PENDING"
    await review(receipt, True, 409)
    own = (await request(first, "GET", API + "/seller/orders", 2, 200)).json()
    report = next(item for item in own if item["id"] == 10)["cod_collection_report"]
    assert report["status"] == "REJECTED" and report["review_reason"] == "Fixture review decision"
    receipt = (await upload(seller_path, 2, 201, seller_fields)).json()["report_id"]
    assert (await review(receipt, True))["payment_status"] == "PENDING"
    await upload(seller_path, 2, 409, seller_fields)
    # Stage completed delivery in the disposable fixture; this test spans financial endpoints only.
    with SessionLocal.begin() as db:
        job = db.get(DeliveryJob, 10)
        job.status = job.delivery.status = job.delivery.seller_order.status = "DELIVERED"
    for parcel, payment_status in ((10, "PARTIALLY_PAID"), (11, "PAID")):
        collection = API + f"/drivers/jobs/{parcel}/cod-collection"
        await upload(collection, 4, 422, {"amount": "90"})
        report_id = (await upload(collection, 4, 201, {"amount": "100"})).json()["report_id"]
        assert (await review(report_id, True))["payment_status"] == payment_status
        await review(report_id, True, 409)
    with SessionLocal() as db:
        assert db.get(Order, 10).payment_status == db.query(Payment).filter_by(order_id=10).one().status == "PAID"
    actual = (await request(second, "GET", reports, 3, 200)).json()
    actual = [row for row in actual if row["delivery_job_id"] in (10, 11)]
    assert {row["kind"] for row in actual} == {"DRIVER_COLLECTION", "DRIVER_ADVANCE", "SELLER_ADVANCE_RECEIPT"}
    assert all(Decimal(row["expected_amount"]) == (100 if row["kind"] == "DRIVER_COLLECTION" else 90)
               for row in actual)
    print("PASS COD identity, role, shop, assigned driver, uploads, evidence, rejection, retries and payments")

    def refund(client, job_id, actor=3):
        return client.post(API + f"/admin/delivery-jobs/{job_id}/failed-return/refund",
                           headers=tokens[actor], json={"reason": "Returned parcel verified"})

    for job_id in (40, 50, 60):  # COD unconfirmed, job in transit, no return evidence.
        assert (await refund(first, job_id)).status_code == 409
    assert (await refund(first, 20, actor=2)).status_code == 403
    responses = await asyncio.gather(refund(first, 20), refund(second, 21))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(r.json() for r in responses if r.status_code == 200)
    assert Decimal(winner["amount"]) == 600 and winner["payment_status"] == "PARTIALLY_REFUNDED"
    replay = await refund(second, winner["job_id"])
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    assert replay.json()["wallet_transaction_id"] == winner["wallet_transaction_id"]
    with SessionLocal.begin() as db:
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
        assert db.query(Wallet).filter_by(user_id=1).one().balance == 600
        assert db.query(DeliveryEvent).filter_by(event_type="FAILED_RETURN_REFUNDED").count() == 1
        # Force only the disposable audit write to fail, after the ledger row has flushed.
        db.execute(text("""CREATE TRIGGER fail_audit BEFORE INSERT ON delivery_events
            WHEN NEW.delivery_job_id=30 AND NEW.event_type='FAILED_RETURN_REFUNDED'
            BEGIN SELECT RAISE(ABORT, 'fixture audit failure'); END"""))
    assert (await refund(first, 30)).status_code == 500
    with SessionLocal.begin() as db:
        assert db.get(Order, 30).payment_status == db.query(Payment).filter_by(order_id=30).one().status == "PAID"
        assert db.query(Wallet).filter_by(user_id=1).one().balance == 600
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
        db.execute(text("DROP TRIGGER fail_audit"))
    same = await asyncio.gather(refund(first, 30), refund(second, 30))
    assert sorted(r.status_code for r in same) == [200, 409]
    with SessionLocal() as db:
        assert db.get(Order, 30).payment_status == db.query(Payment).filter_by(order_id=30).one().status == "REFUNDED"
        assert db.query(Wallet).filter_by(user_id=1).one().balance == 700
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 2
        assert db.query(DeliveryEvent).filter_by(event_type="FAILED_RETURN_REFUNDED").count() == 2
        assert db.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []
        assert db.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
    print("PASS concurrent sibling and same-parcel refunds, caps, rollback, retry, ledger, FK and integrity")

    for delivered, cancel_first in ((70, True), (80, False)):
        collection = API + f"/drivers/jobs/{delivered}/cod-collection"
        report_id = (await upload(collection, 4, 201, {"amount": "100"})).json()["report_id"]
        cancel = API + f"/seller/orders/{delivered+1}/delivery/cancel"
        if cancel_first:
            await request(first, "POST", cancel, 5, 200)
            assert (await review(report_id, True))["payment_status"] == "PAID"
        else:
            assert (await review(report_id, True))["payment_status"] == "PARTIALLY_PAID"
            await request(first, "POST", cancel, 5, 200)
        with SessionLocal() as db:
            order = db.get(Order, delivered)
            assert order.payment_status == order.payment.status == "PAID"
            assert order.payment.amount == 200 and order.payment.paid_at and order.payment.transaction_code
    # Distinct workers submit an advance and cancel its parcel concurrently.
    advance_path = API + "/drivers/jobs/100/cod-advance"
    race = await asyncio.gather(
        first.post(advance_path, headers=tokens[4], data={"amount": "90"},
                   files={"evidence_file": ("proof.png", png, "image/png")}),
        second.post(API + "/seller/orders/100/delivery/cancel", headers=tokens[2]),
    )
    assert tuple(r.status_code for r in race) in {(201, 409), (409, 200)}
    with SessionLocal() as db:
        job = db.get(DeliveryJob, 100)
        advances = db.query(DeliveryEvent).filter_by(delivery_job_id=100, event_type="COD_DRIVER_ADVANCE").count()
        assert (job.status, advances) in {("ARRIVED_AT_SHOP", 1), ("CANCELLED", 0)}
    # Review of a delivered sibling can settle while a previous legacy collection is refunded.
    report = (await upload(API + "/drivers/jobs/91/cod-collection", 4, 201, {"amount": "100"})).json()
    refunded, reviewed = await asyncio.gather(refund(first, 90), review(report["report_id"], True))
    assert refunded.status_code == 200 and Decimal(refunded.json()["amount"]) == 60
    with SessionLocal() as db:
        order = db.get(Order, 90)
        assert order.payment_status == order.payment.status == "PARTIALLY_REFUNDED"
        assert db.query(Wallet).filter_by(user_id=1).one().balance == 760
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 3
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []
    print("PASS sibling cancellation in both sequences, concurrent advance/cancel and COD refund/review")

    for parcel_id in (110, 120):
        await upload(API + f"/drivers/jobs/{parcel_id}/cod-advance", 4, 201, {"amount": "90"})
        if parcel_id == 120:
            with SessionLocal.begin() as db:
                job = db.get(DeliveryJob, parcel_id)
                job.status = job.delivery.status = "RETURN_PENDING"
                job.delivery.seller_order.status = "DELIVERING"
            # Return of goods and return of the advance are tracked independently.
            completed = await request(first, "POST", API + f"/drivers/jobs/{parcel_id}/complete-return", 4, 200)
            assert completed.json()["status"] == "FAILED"
            assert completed.json()["cod"]["return_due"] is True
        pay_back = API + f"/seller/orders/{parcel_id}/cod-advance-return"
        confirm = API + f"/drivers/jobs/{parcel_id}/cod-advance-return-confirm"
        await upload(confirm, 4, 409, {"amount": "90"})
        await upload(pay_back, 5, 404, {"amount": "90"})
        await upload(pay_back, 2, 422, {"amount": "100"})
        returned = (await upload(pay_back, 2, 201, {"amount": "90"})).json()
        assert returned["status"] == "AWAITING_DRIVER"
        await upload(confirm, 6, 404, {"amount": "90"})
        received = (await upload(confirm, 4, 201, {"amount": "90"})).json()
        assert received["status"] == "SETTLED"
        await upload(confirm, 4, 409, {"amount": "90"})
        if parcel_id == 110:
            await request(first, "POST", API + f"/seller/orders/{parcel_id}/delivery/cancel", 2, 200)
        else:
            assert (await refund(first, parcel_id)).status_code == 409
        with SessionLocal() as db:
            order = db.get(Order, parcel_id)
            assert order.payment.status in {"CANCELLED", "PENDING"}
            assert order.payment_status == order.payment.status
            assert db.query(Wallet).filter_by(user_id=1).one().balance == 760
            assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 3
    print("PASS shop return of advance, assigned driver confirmation, cancellation and failed delivery")


async def run(work, network):
    import httpx2
    from app.api.routes import _MEDIA_DIR
    from app.database import engine
    from app.main import app
    assert _MEDIA_DIR.resolve().is_relative_to(work)
    try:
        tokens = seed(work)
        with ExitStack() as processes:
            async with AsyncExitStack() as clients:
                targets = []
                for _ in range(2):
                    url = processes.enter_context(api_process()) if network else "http://disposable"
                    transport = None if network else httpx2.ASGITransport(app=app, raise_app_exceptions=False)
                    client = await clients.enter_async_context(httpx2.AsyncClient(
                        base_url=url, transport=transport, trust_env=False, timeout=15))
                    if network:
                        for attempt in range(50):
                            try:
                                response = await client.get("/health")
                                assert response.status_code == 200 and response.json()["status"] == "ok"
                                break
                            except httpx2.ConnectError as exc:
                                if attempt == 49:
                                    raise RuntimeError("Disposable API loopback connection unavailable") from exc
                                await asyncio.sleep(0.1)
                    targets.append(client)
                await run_checks(*targets, tokens)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(BACKEND))
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="flower-finance-") as folder:
        work = Path(folder).resolve()
        os.chdir(work)
        try:
            keep = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE",
                    "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMSPEC", "PATHEXT"}
            for key in list(os.environ):
                if key.upper() not in keep:
                    del os.environ[key]
            os.environ.update(DATABASE_URL=f"sqlite:///{(work/'finance.sqlite').as_posix()}",
                              MEDIA_ROOT=str(work / "media"), APP_ENV="finance-test")
            for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET"):
                os.environ[key] = secrets.token_urlsafe(48)
            asyncio.run(run(work, args.network))
        finally:
            os.chdir(previous)
    print("PASS two distinct Uvicorn processes over IPv4 HTTP" if args.network else "PASS ASGI in-process")


if __name__ == "__main__":
    main()
