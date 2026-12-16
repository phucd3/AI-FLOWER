"""Commercial loyalty events. Points never move money in a wallet."""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.crm_models import CRMPolicyVersion
from app.models import DeliveryEvent, FinancialCase, SellerOrder
from app.services.commercial_money import round_amount, VND


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class Lot:
    quantity: int
    expires_at: datetime | None
    held: int = 0
    used: int = 0
    reversed: int = 0
    offset: int = 0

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
        elif kind == "REINSTATE":
            lot.reversed -= quantity
        elif kind == "RESTORE":
            lot.used -= quantity
        elif kind == "DEBT_OFFSET":
            lot.used += quantity
            lot.offset += quantity
            self.offsets += quantity
        elif kind == "OFFSET_BACK":
            lot.used -= quantity
            lot.offset -= quantity
            self.offsets -= quantity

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
               policy_id, lot_id, order_id, parcel_id, reverses_entry_id, expires_at, created_at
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

    def append(self, order, policy_id, kind, ref, quantity, *, lot_id=None, hold_id=None, expires_at=None,
               parcel_id=None):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        delta = quantity if kind == "EARN" else -quantity if kind in ("HOLD", "DEBT_OFFSET") else 0
        row = {"id": -1, "entry_type": kind, "source_ref": ref, "policy_id": policy_id, "order_id": order.id,
               "lot_id": lot_id, "parcel_id": parcel_id, "reverses_entry_id": hold_id, "points_quantity": quantity,
               "points_delta": delta, "expires_at": expires_at, "created_at": self.account.now}
        self.account.apply(row)
        row["id"] = self.db.scalar(text("""
            INSERT INTO public.crm_loyalty_ledger (customer_id, order_id, entry_type, source_ref, policy_id,
                lot_id, parcel_id, reverses_entry_id, points_quantity, points_delta, points_balance_after, expires_at, created_at)
            VALUES (:customer, :order_id, :entry_type, :source_ref, :policy_id, :lot_id, :parcel_id,
                :reverses_entry_id, :points_quantity, :points_delta, :balance, :expires_at, :created_at) RETURNING id
        """), {**row, "customer": self.customer_id, "balance": self.account.available})
        if kind == "EARN":
            self.account.lots[row["id"]] = self.account.lots.pop(-1)
        self.rows.append(row)

    def offset_debt(self, order, policy_id):
        # Returning spent points can extinguish a deficit already covered by a
        # different grant. Give that grant back its own points and expiry.
        excess = self.account.offsets - sum(lot.debt for lot in self.account.lots.values())
        if excess > 0:
            for lot_id, lot in reversed(self.account.fifo()):
                prior_debt = lot.debt
                quantity = min(excess + prior_debt, lot.offset)
                if quantity:
                    self.append(order, policy_id, "OFFSET_BACK",
                                f"offset-back:{order.id}:{lot_id}:{self.rows[-1]['id']}", quantity, lot_id=lot_id)
                    excess -= quantity - (prior_debt - lot.debt)
                if not excess:
                    break
        for lot_id, lot in self.account.fifo():
            offset = min(self.account.debt, lot.available(self.account.now))
            if offset:
                self.append(order, policy_id, "DEBT_OFFSET",
                            f"offset:{order.id}:{lot_id}:{self.rows[-1]['id']}", offset, lot_id=lot_id)

    def hold(self, order, policy_id, quantity, *, parcel_id=None):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        if type(quantity) is not int or quantity <= 0:
            raise HTTPException(422, "Số điểm giữ phải là số nguyên dương")
        snapshot = order_snapshot(self.db, order.id)
        if not snapshot or snapshot["policy_id"] != policy_id:
            raise HTTPException(409, "Chính sách điểm không khớp với đơn")
        if parcel_id is not None and not self.db.scalar(select(SellerOrder.id).where(
                SellerOrder.order_id == order.id, SellerOrder.id == parcel_id)):
            raise HTTPException(409, "Kiện không thuộc đơn giữ điểm")
        prior = [row for row in self.rows if row["entry_type"] == "HOLD" and row["order_id"] == order.id
                 and row["parcel_id"] == parcel_id]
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
                scope = f"{order.id}:{parcel_id}" if parcel_id is not None else str(order.id)
                self.append(order, policy_id, "HOLD", f"hold:{scope}:{lot_id}", count,
                            lot_id=lot_id, parcel_id=parcel_id)
                quantity -= count
            if not quantity:
                break

    def finish_hold(self, order, *, capture, parcel_id=None):
        if order.customer_id != self.customer_id:
            raise HTTPException(404, "Không tìm thấy đơn của tài khoản điểm")
        closed = {row["reverses_entry_id"]: row["entry_type"] for row in self.rows
                  if row["entry_type"] in ("REDEEM", "RELEASE") and row["points_quantity"]}
        kind = "REDEEM" if capture else "RELEASE"
        for row in list(self.rows):
            if (row["entry_type"] != "HOLD" or row["order_id"] != order.id
                    or (parcel_id is not None and row["parcel_id"] != parcel_id)):
                continue
            previous = closed.get(row["id"])
            if previous and previous != kind:
                raise HTTPException(409, "Khoản giữ điểm đã được xử lý")
            if not previous:
                self.append(order, row["policy_id"], kind, f"{kind.lower()}:{row['id']}",
                            row["points_quantity"], lot_id=row["lot_id"], hold_id=row["id"], parcel_id=row["parcel_id"])
                self.offset_debt(order, row["policy_id"])

    def restore_spent(self, order, parcel_id, policy_id, target):
        events = [row for row in self.rows if row["order_id"] == order.id and row["parcel_id"] == parcel_id]
        captured = [row for row in events if row["entry_type"] == "REDEEM"]
        restored = {row["lot_id"]: 0 for row in captured}
        for row in events:
            if row["entry_type"] == "RESTORE":
                restored[row["lot_id"]] += row["points_quantity"]
        remaining = min(target, sum(row["points_quantity"] for row in captured)) - sum(restored.values())
        for row in captured:
            if remaining <= 0:
                break
            lot_id = row["lot_id"]
            count = min(remaining, row["points_quantity"] - restored[lot_id])
            if count:
                self.append(order, policy_id, "RESTORE", f"restore:{row['id']}:{restored[lot_id] + count}",
                            count, lot_id=lot_id, parcel_id=parcel_id)
                remaining -= count
        self.offset_debt(order, policy_id)


def earned_points(goods: Decimal, terms) -> int:
    return int(max(goods, Decimal(0)) // terms["earn_vnd"]) * terms["earn_points"]


def _refunded_goods(db, parcel_id):
    cases = db.scalars(select(FinancialCase).where(
        FinancialCase.parcel_id == parcel_id, FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED"))
    return sum((Decimal(row.details["goods"]) for row in cases), Decimal(0))


def _parcel_reward(db, parcel_id):
    return db.execute(text("""
        SELECT points, discount_vnd FROM public.commercial_loyalty_parcel_discount WHERE parcel_id = :id
    """), {"id": parcel_id}).mappings().one_or_none()


def _refund_share(original, goods, subtotal, *, whole_points=False):
    if subtotal <= 0 or goods <= 0:
        return 0
    share = original * min(goods, subtotal) / subtotal
    return int(share) if whole_points else round_amount(share, VND)


def refund_subsidy_vnd(db, parcel, details):
    if not enabled(db):
        return Decimal(0)
    reward = _parcel_reward(db, parcel.id)
    if not reward:
        return Decimal(0)
    previous = _refunded_goods(db, parcel.id)
    discount = Decimal(reward["discount_vnd"])
    new_goods = previous + Decimal(details["goods"])
    return (_refund_share(discount, new_goods, parcel.subtotal)
            - _refund_share(discount, previous, parcel.subtotal))


def sync_spent_refunds(db, order, *, now=None):
    if not enabled(db) or not order.payment:
        return
    snapshot = order_snapshot(db, order.id)
    if not snapshot:
        return
    ledger = None
    for parcel in order.seller_orders:
        reward = _parcel_reward(db, parcel.id)
        if not reward:
            continue
        full = order.payment.status == "REFUNDED" or parcel.status == "CANCELLED"
        if not full and parcel.status == "FAILED" and parcel.delivery:
            full = bool(db.scalar(select(DeliveryEvent.id).where(
                DeliveryEvent.delivery_id == parcel.delivery.id,
                DeliveryEvent.event_type == "FAILED_RETURN_REFUNDED").limit(1)))
        if full and order.payment.method == "COD":
            ledger = ledger or Ledger(db, order.customer_id, now)
            if not any(row["entry_type"] == "REDEEM" and row["parcel_id"] == parcel.id for row in ledger.rows):
                ledger.finish_hold(order, capture=False, parcel_id=parcel.id)
        target = reward["points"] if full else _refund_share(
            reward["points"], _refunded_goods(db, parcel.id), parcel.subtotal, whole_points=True)
        if getattr(parcel,'fulfillment_method','INTERNAL')=='EXTERNAL' and parcel.status!='CANCELLED':
            executed=list(db.scalars(select(FinancialCase).where(FinancialCase.parcel_id==parcel.id,FinancialCase.kind=='REFUND',FinancialCase.status=='APPLIED')))
            item_discount=sum((Decimal((case.outcome or {}).get('points_subsidy_reversed_vnd',0)) for case in executed),Decimal(0))
            target=int(Decimal(reward['points'])*item_discount/Decimal(reward['discount_vnd']))
        if target:
            if ledger is None:
                ledger = Ledger(db, order.customer_id, now)
            ledger.restore_spent(order, parcel.id, snapshot["policy_id"], target)


def sync_order_award(db, order, *, now=None):
    """Recompute entitlements from durable paid/delivery/refund facts in the order lock."""
    from app.commercial_cod import require_order
    if order is not None:
        require_order(db, order.id)
    if not enabled(db) or order is None or not order.payment:
        return
    # Sessions disable autoflush. The current review/refund must be visible to
    # the evidence query before projecting the ledger in this transaction.
    db.flush()
    sync_spent_refunds(db, order, now=now)
    if order.payment.status not in {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"} or not order.payment.paid_at:
        return
    parcels = order.seller_orders
    if not parcels:
        return
    snapshot = order_snapshot(db, order.id)
    if not snapshot:
        return
    delivered = {parcel.id: parcel.subtotal for parcel in parcels if parcel.status == "DELIVERED"}
    if order.payment.method == "COD":
        from app.services.cod_service import confirmed_collections
        receipts = confirmed_collections(db, order.id)
        delivered = {p.id: p.subtotal for p in parcels if p.id in delivered and p.delivery
                     and receipts.get(p.id) == p.subtotal + p.delivery.delivery_fee}
    refund_goods = {pid: Decimal(0) for pid in delivered}
    for case in db.scalars(select(FinancialCase).where(
            FinancialCase.parcel_id.in_(delivered), FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED")):
        refund_goods[case.parcel_id] += Decimal(case.details["goods"])
    eligible = sum((max(amount - refund_goods[pid], Decimal(0)) for pid, amount in delivered.items()), Decimal(0))
    target = 0 if order.payment.status == "REFUNDED" else earned_points(eligible, snapshot["terms"])
    ledger = Ledger(db, order.customer_id, now)
    grants = [r["id"] for r in ledger.rows if r["entry_type"] == "EARN" and
              r["order_id"] == order.id and r["policy_id"] == snapshot["policy_id"]]
    if not grants and any(p.status not in {"DELIVERED", "FAILED", "CANCELLED"} for p in parcels):
        return
    lots = ledger.account.lots
    delta = target - sum(lots[key].quantity - lots[key].reversed for key in grants)
    for key in reversed(grants):
        if not delta:
            break
        lot = lots[key]
        if delta > 0:
            quantity = min(delta, lot.reversed)
            kind = "REINSTATE"
            delta -= quantity
        else:
            quantity = min(-delta, lot.quantity - lot.reversed)
            kind = "REVERSAL"
            delta += quantity
        if quantity:
            ledger.append(order, snapshot["policy_id"], kind,
                          f"award:{order.id}:{key}:{ledger.rows[-1]['id']}", quantity, lot_id=key)
    if delta > 0:
        ref = f"earn:{order.id}" if not grants else f"earn:{order.id}:after:{ledger.rows[-1]['id']}"
        expiry = ledger.account.now + timedelta(days=snapshot["terms"]["expiry_days"])
        ledger.append(order, snapshot["policy_id"], "EARN", ref, delta, expires_at=expiry)
    ledger.offset_debt(order, snapshot["policy_id"])
