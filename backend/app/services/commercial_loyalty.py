"""Commercial loyalty events. Points never move money in a wallet."""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.crm_models import CRMPolicyVersion
from app.models import FinancialCase


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class Lot:
    quantity: int
    expires_at: datetime | None
    held: int = 0
    used: int = 0
    reversed: int = 0

    def available(self, now):
        return 0 if self.expires_at and self.expires_at <= now else max(
            self.quantity - self.held - self.used - self.reversed, 0)

    @property
    def debt(self):
        return max(self.used + self.reversed - self.quantity, 0)


@dataclass
class Account:
    now: datetime
    lots: dict[int, Lot] = field(default_factory=dict)
    offsets: int = 0

    def fifo(self):
        return sorted(self.lots.items(), key=lambda row: (row[1].expires_at or datetime.max, row[0]))

    @property
    def debt(self):
        return max(sum(lot.debt for lot in self.lots.values()) - self.offsets, 0)

    @property
    def available(self):
        return max(sum(lot.available(self.now) for lot in self.lots.values()) - self.debt, 0)

    @property
    def held(self):
        return sum(lot.held for lot in self.lots.values())

    def apply(self, row):
        quantity = row.get("points_quantity")
        kind = row["entry_type"]
        if quantity is None:
            self.apply_legacy(row)
            return
        if kind == "EARN":
            self.lots[row["id"]] = Lot(quantity, row["expires_at"])
            return
        lot = self.lots[row["lot_id"]]
        if kind == "HOLD":
            lot.held += quantity
        elif kind in ("REDEEM", "RELEASE"):
            lot.held -= quantity
            if kind == "REDEEM":
                lot.used += quantity
        elif kind == "REVERSAL":
            lot.reversed += quantity
        elif kind == "DEBT_OFFSET":
            lot.used += quantity
            self.offsets += quantity

    def apply_legacy(self, row):
        delta = row["points_delta"]
        if delta > 0:
            self.lots[row["id"]] = Lot(delta, row["expires_at"])
            return
        remaining = -delta
        linked = row.get("reverses_entry_id")
        if linked in self.lots:
            lot = self.lots[linked]
            lot.reversed += min(remaining, max(lot.quantity - lot.used - lot.reversed, 0))
            return
        for _, lot in self.fifo():
            # The old ledger did not store redemption lots. Apply debits to
            # grants as of the original event, before evaluating today's expiry.
            if row["entry_type"] == "EXPIRE" and lot.expires_at and lot.expires_at <= row["created_at"]:
                available = max(lot.quantity - lot.used - lot.reversed, 0)
            else:
                available = lot.available(row["created_at"])
            debit = min(available, remaining)
            lot.used += debit
            remaining -= debit
            if not remaining:
                break


def account_from_rows(rows, now):
    account = Account(now)
    for row in rows:
        account.apply(row)
    return account


def enabled(db):
    return settings.commercial_live and db.get_bind().dialect.name == "postgresql"


def history(db, customer_id):
    return list(db.execute(text("""
        SELECT id, entry_type, source_ref, points_delta, points_balance_after, points_quantity,
               policy_id, lot_id, order_id, reverses_entry_id, expires_at, created_at
        FROM public.crm_loyalty_ledger WHERE customer_id = :customer ORDER BY id
    """), {"customer": customer_id}).mappings())


def active_policy(db):
    return db.scalar(select(CRMPolicyVersion).where(
        CRMPolicyVersion.policy_type == "LOYALTY", CRMPolicyVersion.status == "APPROVED"
    ).order_by(CRMPolicyVersion.version.desc()).limit(1))


def snapshot_order(db, order, policy):
    if policy:
        db.execute(text("""
            INSERT INTO public.crm_loyalty_order_policy (order_id, policy_id, terms)
            VALUES (:order, :policy, CAST(:terms AS jsonb))
        """), {"order": order.id, "policy": policy.id, "terms": json.dumps(policy.policy_json)})


def order_snapshot(db, order_id):
    return db.execute(text("""
        SELECT policy_id, terms FROM public.crm_loyalty_order_policy WHERE order_id = :order
    """), {"order": order_id}).mappings().one_or_none()


class Ledger:
    """Hold, capture and release are serialized for each customer's points."""

    def __init__(self, db, customer_id, now=None):
        self.db = db
        self.customer_id = customer_id
        db.execute(text("SELECT pg_advisory_xact_lock(414914084, :customer)"), {"customer": customer_id})
        self.rows = history(db, customer_id)
        self.account = account_from_rows(self.rows, now or utcnow())

    def append(self, order, policy_id, kind, ref, quantity, *, lot_id=None, hold_id=None, expires_at=None):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        delta = quantity if kind == "EARN" else -quantity if kind in ("HOLD", "DEBT_OFFSET") else 0
        row = {"id": -1, "entry_type": kind, "source_ref": ref, "policy_id": policy_id, "order_id": order.id,
               "lot_id": lot_id, "reverses_entry_id": hold_id, "points_quantity": quantity,
               "points_delta": delta, "expires_at": expires_at, "created_at": self.account.now}
        self.account.apply(row)
        row["id"] = self.db.scalar(text("""
            INSERT INTO public.crm_loyalty_ledger (customer_id, order_id, entry_type, source_ref, policy_id,
                lot_id, reverses_entry_id, points_quantity, points_delta, points_balance_after, expires_at, created_at)
            VALUES (:customer, :order_id, :entry_type, :source_ref, :policy_id, :lot_id, :reverses_entry_id,
                :points_quantity, :points_delta, :balance, :expires_at, :created_at) RETURNING id
        """), {**row, "customer": self.customer_id, "balance": self.account.available})
        if kind == "EARN":
            self.account.lots[row["id"]] = self.account.lots.pop(-1)
        self.rows.append(row)

    def offset_debt(self, order, policy_id):
        for lot_id, lot in self.account.fifo():
            offset = min(self.account.debt, lot.available(self.account.now))
            if offset:
                self.append(order, policy_id, "DEBT_OFFSET",
                            f"offset:{order.id}:{lot_id}:{self.rows[-1]['id']}", offset, lot_id=lot_id)

    def hold(self, order, policy_id, quantity):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        if type(quantity) is not int or quantity <= 0:
            raise HTTPException(422, "Số điểm giữ phải là số nguyên dương")
        snapshot = order_snapshot(self.db, order.id)
        if not snapshot or snapshot["policy_id"] != policy_id:
            raise HTTPException(409, "Chính sách điểm không khớp với đơn")
        prior = [row for row in self.rows if row["entry_type"] == "HOLD" and row["order_id"] == order.id]
        if prior:
            if sum(row["points_quantity"] for row in prior) != quantity:
                raise HTTPException(409, "Đơn đã giữ số điểm khác")
            return
        if not 0 < quantity <= self.account.available:
            raise HTTPException(409, "Số điểm khả dụng không đủ")
        self.offset_debt(order, policy_id)
        for lot_id, lot in self.account.fifo():
            count = min(quantity, lot.available(self.account.now))
            if count:
                self.append(order, policy_id, "HOLD", f"hold:{order.id}:{lot_id}", count, lot_id=lot_id)
                quantity -= count
            if not quantity:
                break

    def finish_hold(self, order, *, capture):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        closed = {row["reverses_entry_id"]: row["entry_type"] for row in self.rows
                  if row["entry_type"] in ("REDEEM", "RELEASE") and row["points_quantity"]}
        kind = "REDEEM" if capture else "RELEASE"
        for row in list(self.rows):
            if row["entry_type"] != "HOLD" or row["order_id"] != order.id:
                continue
            previous = closed.get(row["id"])
            if previous and previous != kind:
                raise HTTPException(409, "Khoản giữ điểm đã được xử lý")
            if not previous:
                self.append(order, row["policy_id"], kind, f"{kind.lower()}:{row['id']}",
                            row["points_quantity"], lot_id=row["lot_id"], hold_id=row["id"])


def earned_points(goods: Decimal, terms) -> int:
    return int(max(goods, Decimal(0)) // terms["earn_vnd"]) * terms["earn_points"]


def sync_order_award(db, order, *, now=None):
    """Recompute entitlements from durable paid/delivery/refund facts in the order lock."""
    if not enabled(db) or order is None or not order.payment:
        return
    if order.payment.status not in {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"} or not order.payment.paid_at:
        return
    parcels = order.seller_orders
    if not parcels or any(parcel.status not in {"DELIVERED", "FAILED", "CANCELLED"} for parcel in parcels):
        return
    snapshot = order_snapshot(db, order.id)
    if not snapshot:
        return
    delivered = {parcel.id: parcel.subtotal for parcel in parcels if parcel.status == "DELIVERED"}
    refund_goods = {pid: Decimal(0) for pid in delivered}
    for case in db.scalars(select(FinancialCase).where(
            FinancialCase.parcel_id.in_(delivered), FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED")):
        refund_goods[case.parcel_id] += Decimal(case.details["goods"])
    eligible = sum((max(amount - refund_goods[pid], Decimal(0)) for pid, amount in delivered.items()), Decimal(0))
    target = 0 if order.payment.status == "REFUNDED" else earned_points(eligible, snapshot["terms"])
    ledger = Ledger(db, order.customer_id, now)
    grant_ref = f"earn:{order.id}"
    grant = next((row for row in ledger.rows if row["source_ref"] == grant_ref), None)
    if not grant:
        if target:
            expiry = ledger.account.now + timedelta(days=snapshot["terms"]["expiry_days"])
            ledger.append(order, snapshot["policy_id"], "EARN", grant_ref, target, expires_at=expiry)
    else:
        lot = ledger.account.lots[grant["id"]]
        reversal = lot.quantity - lot.reversed - target
        if reversal > 0:
            ledger.append(order, snapshot["policy_id"], "REVERSAL",
                          f"reverse:{order.id}:{lot.reversed + reversal}", reversal, lot_id=grant["id"])
    ledger.offset_debt(order, snapshot["policy_id"])
