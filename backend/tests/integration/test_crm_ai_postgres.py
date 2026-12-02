"""Reporting and support lifecycle on the guarded disposable PostgreSQL harness."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Barrier
from uuid import uuid4

from sqlalchemy import func, select, text

from app.api import commercial_mis as mis
from app.database import SessionLocal
from app.models import Order, Payment, User


def make_customer(db, label):
    customer = User(email=f"{label}@example.org", full_name="QA09 Customer", role="CUSTOMER", password_hash="unused")
    db.add(customer)
    db.flush()
    return customer.id


def test_ai_followup_is_mature_and_uses_payment_dates():
    with SessionLocal.begin() as db:
        db.execute(text("""CREATE TABLE public.commercial_ai_advice (
            customer_id integer NOT NULL REFERENCES public.users(id),
            created_at timestamp NOT NULL, gemini_used boolean NOT NULL)"""))
        mature, edge, recent = [make_customer(db, label) for label in ("qa09-mature", "qa09-edge", "qa09-recent")]
        db.execute(text("""INSERT INTO public.commercial_ai_advice(customer_id,created_at,gemini_used)
            VALUES (:m,'2026-11-01',true),(:m,'2026-11-02',false),(:e,'2026-11-01',false),(:r,'2026-11-09',false)"""),
            {"m": mature, "e": edge, "r": recent})
        for uid, paid in [(mature, datetime(2026, 11, 7)), (edge, datetime(2026, 11, 8)),
                          (recent, datetime(2026, 11, 9, 1))]:
            db.add(Order(customer_id=uid, total_amount=100000, status="DELIVERED", payment_status="PAID",
                         created_at=datetime(2026, 10, 31), shipping_address="Fixture", recipient_name="Fixture",
                         recipient_phone="0900000001", requested_delivery_date=date(2026, 11, 7),
                         payment=Payment(method="PAYOS", amount=100000, status="PAID", paid_at=paid)))
        db.flush()
        assert mis._ai_followup(db, datetime(2026, 11, 1), datetime(2026, 11, 10), datetime(2026, 11, 10)) == (3, 2, 1, 1)
        assert mis._ai_followup(db, datetime(2026, 11, 9), datetime(2026, 11, 10), datetime(2026, 11, 10)) == (1, 0, 0, 0)


def test_reporting_snapshot_and_concurrent_ticket_replay():
    with SessionLocal.begin() as db:
        uid = make_customer(db, "qa09-ticket")
    barrier = Barrier(2)
    ticket_key = uuid4().hex

    def submit():
        with SessionLocal() as db:
            user = db.get(User, uid)
            barrier.wait(timeout=5)
            return mis.create_crm_ticket(mis.CRMTicketCreate(category="GENERAL", subject="Support ticket",
                description="Fixture details"), user=user, db=db, idempotency_key=ticket_key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(submit) for _ in range(2)]
        assert first.result(timeout=15)["id"] == second.result(timeout=15)["id"]

    @mis._reporting_snapshot
    def read(db):
        assert db.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        assert db.scalar(text("SHOW transaction_read_only")) == "on"
        count = select(func.count(mis.CRMSupportTicket.id)).where(mis.CRMSupportTicket.customer_id == uid)
        assert db.scalar(count) == 1
        with SessionLocal.begin() as writer:
            writer.add(mis.CRMSupportTicket(customer_id=uid, category="GENERAL", subject="Second ticket",
                                          description="Fixture details", priority="NORMAL", status="OPEN"))
        assert db.scalar(count) == 1

    with SessionLocal() as db:
        read(db)
