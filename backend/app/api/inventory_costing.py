"""Additive, TEST-gated supplier, lot and costing API."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import InventoryBatch, Order, OrderItem, Product, ProductVariant, Seller, SellerOrder, Shop, User

router = APIRouter(prefix="/seller/inventory-costing")
Ref = Annotated[str, Field(min_length=3, max_length=100)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Qty = Annotated[int, Field(gt=0, le=1000000)]
VN = timezone(timedelta(hours=7))
LONG_LIFE_DATE = date(9999, 12, 31)


class SupplierIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    code: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")]
    name: Annotated[str, Field(min_length=1, max_length=120)]
    contact: Annotated[str | None, Field(max_length=120)] = None
    address: Annotated[str | None, Field(max_length=255)] = None
    active: bool = True


class ReceiptIn(BaseModel):
    variant_id: int
    supplier_id: int
    code: Annotated[str, Field(min_length=1, max_length=80)]
    quantity: Qty
    unit_cost: Money
    received_on: date
    expires_on: date | None = None
    policy: Literal["FEFO", "LONG_LIFE"]
    evidence: Ref


class AdjustmentIn(BaseModel):
    action: Literal["COUNT_IN", "COUNT_OUT", "WASTE"]
    quantity: Qty
    evidence: Ref


class ReturnIn(BaseModel):
    batch_id: int
    quantity: Qty
    condition: Literal["GOOD", "DAMAGED", "EXPIRED"]
    evidence: Ref


class ExpensesIn(BaseModel):
    start: date
    end: date
    packing: Money
    seller_freight: Money
    operations: Money
    evidence_ref: Ref


def _shop(db, user, shop_id):
    if not settings.commercial_live or user.role != "SELLER":
        raise HTTPException(403, "Chỉ nhà bán được truy cập dữ liệu kho của shop")
    shop = db.scalar(select(Shop).join(Seller, Seller.id == Shop.seller_id).where(Shop.id == shop_id, Seller.user_id == user.id))
    if not shop:
        raise HTTPException(404, "Không tìm thấy shop")
    return shop


def _enabled(db):
    return (settings.commercial_data_mode == "TEST" and db.get_bind().dialect.name == "postgresql"
            and db.scalar(text("SELECT to_regclass('public.inventory_movements') IS NOT NULL")))


def _require(db, user, shop_id):
    _shop(db, user, shop_id)
    if not _enabled(db):
        raise HTTPException(404, "Kho giá vốn chưa được triển khai tại môi trường này")


def _variant(db, shop_id, variant_id):
    value = db.scalar(select(ProductVariant).join(Product).where(
        Product.shop_id == shop_id, ProductVariant.id == variant_id).with_for_update(of=ProductVariant))
    if not value:
        raise HTTPException(404, "Không tìm thấy SKU của shop")
    return value


def _batch(db, shop_id, batch_id):
    value = db.scalar(select(InventoryBatch).join(ProductVariant).join(Product).where(
        Product.shop_id == shop_id, InventoryBatch.id == batch_id))
    if not value:
        raise HTTPException(404, "Không tìm thấy lô của shop")
    _variant(db, shop_id, value.variant_id)
    return db.get(InventoryBatch, batch_id, with_for_update=True, populate_existing=True)


def _prior(db, batch_id, key, action, quantity, evidence, item_id=None, disposition=None):
    row = db.execute(text("SELECT * FROM inventory_movements WHERE batch_id=:batch AND request_key=:key"),
                     {"batch": batch_id, "key": key}).mappings().first()
    if row and (row["action"], row["quantity"], row["evidence_ref"], row["order_item_id"], row["disposition"]) != (action, quantity, evidence, item_id, disposition):
        raise HTTPException(409, "Khóa yêu cầu đã dùng cho thao tác khác")
    return row


def _post(db, batch, user, key, action, quantity, evidence, item_id=None, disposition=None):
    movement_id = db.scalar(text("""
        INSERT INTO inventory_movements(batch_id,actor_id,order_item_id,action,quantity,evidence_ref,request_key,disposition)
        VALUES (:batch,:actor,:item,:action,:quantity,:proof,:key,:disposition) RETURNING id
    """), {"batch": batch.id, "actor": user.id, "item": item_id, "action": action,
           "quantity": quantity, "proof": evidence, "key": key, "disposition":disposition})
    db.commit()
    return {"id": movement_id}


@router.get("/{shop_id}/availability")
def availability(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _shop(db, user, shop_id)
    return {"enabled": bool(_enabled(db))}


@router.get("/{shop_id}/suppliers")
def suppliers(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    return [dict(row) for row in db.execute(text("""
        SELECT s.*, COALESCE(SUM(m.quantity*d.unit_cost),0) AS received_value,
               COALESCE(SUM(m.quantity),0) AS received_units, COALESCE(SUM(b.wasted_quantity),0) AS wasted_units
        FROM inventory_suppliers s LEFT JOIN inventory_lot_details d ON d.supplier_id=s.id
        LEFT JOIN inventory_batches b ON b.id=d.batch_id
        LEFT JOIN inventory_movements m ON m.batch_id=b.id AND m.action='RECEIPT'
        WHERE s.shop_id=:shop GROUP BY s.id ORDER BY s.active DESC,s.name
    """), {"shop": shop_id}).mappings()]


@router.put("/{shop_id}/suppliers/{code}")
def save_supplier(shop_id: int, code: str, payload: SupplierIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    if code != payload.code:
        raise HTTPException(422, "Mã nhà cung cấp không khớp")
    result = db.scalar(text("""
        INSERT INTO inventory_suppliers(shop_id,code,name,contact,address,active)
        VALUES (:shop,:code,:name,:contact,:address,:active)
        ON CONFLICT (shop_id,code) DO UPDATE SET name=excluded.name,contact=excluded.contact,
            address=excluded.address,active=excluded.active RETURNING id
    """), {"shop": shop_id, **payload.model_dump()})
    db.commit()
    return {"id": result}


@router.get("/{shop_id}/lots")
def lots(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    return [dict(row) for row in db.execute(text("""
        SELECT b.id,b.batch_code,p.name AS product,v.name AS variant,v.sku,b.received_at,b.expires_at,
               b.quantity,b.available_quantity,b.wasted_quantity,b.status,d.unit_cost,d.receipt_ref,d.shelf_policy,s.name AS supplier
        FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN inventory_lot_details d ON d.batch_id=b.id LEFT JOIN inventory_suppliers s ON s.id=d.supplier_id
        WHERE p.shop_id=:shop ORDER BY b.received_at DESC,b.id DESC
    """), {"shop": shop_id}).mappings()]


@router.get("/{shop_id}/lots/{batch_id}/history")
def history(shop_id: int, batch_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    return [dict(row) for row in db.execute(text("""
        SELECT m.id,m.action,m.quantity,m.order_item_id,m.evidence_ref,m.disposition,m.actor_id,m.created_at
        FROM inventory_movements m JOIN inventory_batches b ON m.batch_id=b.id
        JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        WHERE p.shop_id=:shop AND b.id=:batch ORDER BY m.id DESC
    """), {"shop": shop_id, "batch": batch_id}).mappings()]


@router.post("/{shop_id}/lots", status_code=201)
def receive(shop_id: int, payload: ReceiptIn, key: Key, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    variant = _variant(db, shop_id, payload.variant_id)
    today = datetime.now(VN).date()
    expires = (payload.expires_on or LONG_LIFE_DATE) if payload.policy == "LONG_LIFE" else payload.expires_on
    if not variant.sku or payload.received_on > today or not expires or expires < today:
        raise HTTPException(422, "Kiểm tra SKU, ngày nhập và hạn bảo quản")
    received_at = datetime.combine(payload.received_on, datetime.min.time(), VN).astimezone(timezone.utc).replace(tzinfo=None)
    batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant.id,
                                                   InventoryBatch.batch_code == payload.code))
    if batch:
        prior = _prior(db, batch.id, key, "RECEIPT", payload.quantity, payload.evidence)
        details = db.execute(text("SELECT * FROM inventory_lot_details WHERE batch_id=:batch"),
                             {"batch": batch.id}).mappings().first()
        if (prior and details and details["supplier_id"] == payload.supplier_id and details["unit_cost"] == payload.unit_cost
                and details["shelf_policy"] == payload.policy and batch.expires_at == expires and batch.received_at == received_at):
            return {"id": prior["id"]}
        raise HTTPException(409, "Mã lô đã được dùng")
    if variant.stock_quantity and not db.scalar(select(InventoryBatch.id).where(InventoryBatch.variant_id == variant.id).limit(1)):
        raise HTTPException(409, "Cần kiểm kê tồn cũ trước khi chuyển SKU sang quản lý theo lô")
    supplier = db.scalar(text("SELECT id FROM inventory_suppliers WHERE id=:id AND shop_id=:shop AND active FOR SHARE"),
                         {"id": payload.supplier_id, "shop": shop_id})
    if supplier is None:
        raise HTTPException(404, "Nhà cung cấp không khả dụng")
    batch = InventoryBatch(variant_id=variant.id, batch_code=payload.code, quantity=payload.quantity,
                           available_quantity=payload.quantity, expires_at=expires, received_at=received_at)
    db.add(batch)
    db.flush()
    db.execute(text("""INSERT INTO inventory_lot_details(batch_id,supplier_id,receipt_ref,unit_cost,shelf_policy)
                       VALUES (:batch,:supplier,:proof,:cost,:policy)"""),
               {"batch": batch.id, "supplier": supplier, "proof": payload.evidence, "cost": payload.unit_cost, "policy": payload.policy})
    return _post(db, batch, user, key, "RECEIPT", payload.quantity, payload.evidence)


@router.post("/{shop_id}/lots/{batch_id}/adjust")
def adjust(shop_id: int, batch_id: int, payload: AdjustmentIn, key: Key,
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    batch = _batch(db, shop_id, batch_id)
    prior = _prior(db, batch.id, key, payload.action, payload.quantity, payload.evidence)
    if prior:
        return {"id": prior["id"]}
    if payload.action == "COUNT_IN":
        if batch.expires_at < datetime.now(VN).date() or batch.status not in {"ACTIVE", "DEPLETED"}:
            raise HTTPException(409, "Lô đóng hoặc quá hạn")
        batch.quantity += payload.quantity
        batch.available_quantity += payload.quantity
        batch.status = "ACTIVE"
    else:
        if batch.available_quantity < payload.quantity:
            raise HTTPException(409, "Số lượng vượt tồn khả dụng")
        batch.available_quantity -= payload.quantity
        if payload.action == "WASTE":
            batch.wasted_quantity += payload.quantity
        else:
            batch.quantity -= payload.quantity
        if batch.available_quantity == 0 and batch.status == "ACTIVE":
            batch.status = "DEPLETED"
    return _post(db, batch, user, key, payload.action, payload.quantity, payload.evidence)


@router.post("/{shop_id}/returns/{item_id}")
def return_item(shop_id: int, item_id: int, payload: ReturnIn, key: Key,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    item_order = select(OrderItem.order_id).where(OrderItem.id == item_id, OrderItem.shop_id == shop_id).scalar_subquery()
    order = db.scalar(select(Order).where(Order.id == item_order).with_for_update())
    if not order:
        raise HTTPException(404, "Không tìm thấy dòng đơn thuộc shop")
    item = db.get(OrderItem, item_id)
    parcel = db.scalar(select(SellerOrder).where(SellerOrder.order_id == order.id, SellerOrder.shop_id == shop_id))
    batch = _batch(db, shop_id, payload.batch_id)
    action = "RETURN" if payload.condition == "GOOD" else "RETURN_WASTE"
    prior = _prior(db, batch.id, key, action, payload.quantity, payload.evidence, item.id, payload.condition)
    if prior:
        return {"id": prior["id"]}
    if db.scalar(text("SELECT id FROM inventory_movements WHERE order_item_id=:item AND batch_id=:batch AND evidence_ref=:evidence"),
                 {"item": item.id, "batch": batch.id, "evidence": payload.evidence}):
        raise HTTPException(409, "Chứng từ này đã nhập cho dòng hàng và lô")
    info = item.inventory_reservation or {}
    maximum = next((lot["quantity"] for lot in info.get("lots", []) if lot["batch_id"] == batch.id), 0)
    already = db.scalar(text("SELECT COALESCE(SUM(quantity),0) FROM inventory_movements WHERE order_item_id=:item AND batch_id=:batch"),
                        {"item": item.id, "batch": batch.id})
    # A failed parcel may still be eligible for re-delivery. Its stock remains reserved.
    if (not parcel or parcel.status != "DELIVERED" or info.get("released") or batch.variant_id != item.variant_id
            or already + payload.quantity > maximum):
        raise HTTPException(409, "Lô xuất không khớp, chưa giao hoặc số hoàn vượt số đã xuất")
    if action == "RETURN":
        if batch.expires_at < datetime.now(VN).date() or batch.status not in {"ACTIVE", "DEPLETED"}:
            raise HTTPException(409, "Lô đóng hoặc hết hạn, cần ghi nhận hao hụt")
        batch.available_quantity += payload.quantity
        batch.status = "ACTIVE"
    else:
        batch.wasted_quantity += payload.quantity
    return _post(db, batch, user, key, action, payload.quantity, payload.evidence, item.id, payload.condition)


@router.post("/{shop_id}/expense-declarations")
def declare_expenses(shop_id: int, payload: ExpensesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    if not 0 < (payload.end - payload.start).days <= 366 or payload.end > datetime.now(VN).date() + timedelta(days=1):
        raise HTTPException(422, "Chọn kỳ chi phí đã phát sinh")
    values = {"shop":shop_id, "actor":user.id, **payload.model_dump()}
    result = db.execute(text("""
        INSERT INTO inventory_period_expenses(shop_id,period_start,period_end,packing,seller_freight,operations,evidence_ref,declared_by)
        VALUES (:shop,:start,:end,:packing,:seller_freight,:operations,:evidence_ref,:actor) ON CONFLICT DO NOTHING
    """),values)
    if result.rowcount != 1:
        prior = db.execute(text("""
            SELECT packing,seller_freight,operations,evidence_ref FROM inventory_period_expenses
            WHERE shop_id=:shop AND period_start=:start AND period_end=:end
        """),values).mappings().one()
        if any(prior[field] != values[field] for field in prior):
            raise HTTPException(409, "Kỳ này đã có bản khai chi phí khác")
    db.commit()
    return {"recorded":True}


@router.get("/{shop_id}/report")
def report(shop_id: int, start: date, end: date, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.api.commercial_mis import _finance_rows, _finance_summary

    _require(db, user, shop_id)
    shop = _shop(db, user, shop_id)
    rows = _finance_rows(db, start, end, shop_id=shop_id, seller_id=shop.seller_id)
    finance = _finance_summary(rows)
    delivered_ids = [row["order_id"] for row in rows if row["parcel_status"] == "DELIVERED"
                     and row["payment_status"] in {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"}]
    paid_lines = db.scalars(select(OrderItem).where(OrderItem.order_id.in_(delivered_ids), OrderItem.shop_id == shop_id)).all()
    cost_rows = db.execute(text("""
        SELECT d.batch_id,d.unit_cost,d.supplier_id FROM inventory_lot_details d
        JOIN inventory_suppliers s ON s.id=d.supplier_id WHERE s.shop_id=:shop
    """), {"shop":shop_id}).all()
    costs = {batch_id:(cost,supplier) for batch_id,cost,supplier in cost_rows}
    returns = {(item,batch): amount for item,batch,amount in db.execute(text("""
        SELECT m.order_item_id,m.batch_id,SUM(m.quantity) FROM inventory_movements m
        JOIN order_items i ON i.id=m.order_item_id
        WHERE i.shop_id=:shop AND m.action='RETURN' GROUP BY m.order_item_id,m.batch_id
    """), {"shop":shop_id})}
    costs_known = Decimal(0)
    measured = total = 0
    breakdown = {}
    for item in paid_lines:
        total += item.quantity
        allocation = item.inventory_reservation or {}
        if allocation.get("released") or allocation.get("source") != "BATCH":
            continue
        for lot in allocation.get("lots", []):
            batch_id, count = lot["batch_id"], lot["quantity"]
            cost = costs.get(batch_id)
            if cost is None:
                continue
            measured += count
            returned = returns.get((item.id,batch_id),0)
            value = (count - returned) * cost[0]
            costs_known += value
            entry = breakdown.setdefault((item.product_id,item.variant_id,cost[1]),
                {"product":item.product_name,"variant_id":item.variant_id,"supplier_id":cost[1],"cogs":Decimal(0),"units":0})
            entry["cogs"] += value
            entry["units"] += count - returned
    stock = db.execute(text("""
        SELECT COALESCE(SUM(b.available_quantity) FILTER (WHERE b.expires_at >= :today AND b.status='ACTIVE'),0),
           COALESCE(SUM(b.available_quantity) FILTER (WHERE b.expires_at >= :today AND b.status='ACTIVE' AND d.unit_cost IS NOT NULL),0),
           COALESCE(SUM(b.available_quantity*d.unit_cost) FILTER (WHERE b.expires_at >= :today AND b.status='ACTIVE'),0)
        FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN inventory_lot_details d ON d.batch_id=b.id WHERE p.shop_id=:shop
    """), {"shop":shop_id,"today":datetime.now(VN).date()}).one()
    uncosted_nonlot = db.scalar(text("""
        SELECT COALESCE(SUM(v.stock_quantity),0) FROM product_variants v JOIN products p ON p.id=v.product_id
        WHERE p.shop_id=:shop AND v.availability_type='IN_STOCK'
        AND NOT EXISTS (SELECT 1 FROM inventory_batches b WHERE b.variant_id=v.id)
    """), {"shop":shop_id})
    start_utc, end_utc = (datetime.combine(day,datetime.min.time(),VN).astimezone(timezone.utc).replace(tzinfo=None)
                          for day in (start,end))
    waste, unknown_waste = db.execute(text("""
        SELECT COALESCE(SUM(m.quantity*d.unit_cost),0), COUNT(*) FILTER (WHERE d.unit_cost IS NULL)
        FROM inventory_movements m JOIN inventory_batches b ON b.id=m.batch_id
        JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN inventory_lot_details d ON d.batch_id=b.id
        WHERE p.shop_id=:shop AND m.action IN ('WASTE','COUNT_OUT') AND m.created_at>=:start AND m.created_at<:end
    """), {"shop":shop_id,"start":start_utc,"end":end_utc}).one()
    settled = [row for row in rows if row["settlement_status"]=="SETTLED"]
    recognized = finance["seller_revenue_after_refunds_vnd"] if all(
        row["settlement_status"] == "SETTLED" for row in rows if row["order_id"] in delivered_ids) else None
    complete = measured == total and bool(paid_lines)
    gross = Decimal(recognized) - costs_known if complete and recognized is not None and settled else None
    legacy_waste = db.scalar(text("""
        SELECT EXISTS(
            SELECT 1 FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
            WHERE p.shop_id=:shop AND b.wasted_quantity > COALESCE((
                SELECT sum(quantity) FROM inventory_movements m WHERE m.batch_id=b.id AND m.action IN ('WASTE','RETURN_WASTE')),0))
    """), {"shop":shop_id})
    expenses = db.execute(text("""
        SELECT packing,seller_freight,operations FROM inventory_period_expenses
        WHERE shop_id=:shop AND period_start=:start AND period_end=:end
    """),{"shop":shop_id,"start":start,"end":end}).mappings().first()
    profit = gross - waste - sum(expenses.values(),Decimal(0)) if gross is not None and expenses and not unknown_waste and not legacy_waste else None
    margin = profit * 100 / Decimal(recognized) if profit is not None and Decimal(recognized) > 0 else None
    return {
        "finance": finance, "units_costed":measured, "units_observed":total,
        "known_cogs_vnd":str(costs_known), "cogs_vnd":str(costs_known) if complete else None,
        "available_units":int(stock[0]+uncosted_nonlot),"costed_available_units":int(stock[1]),
        "known_available_value_vnd":str(stock[2]),
        "inventory_value_vnd":str(stock[2]) if stock[0]+uncosted_nonlot==stock[1] else None,
        "recorded_waste_cost_vnd":str(waste), "unpriced_waste_events":unknown_waste, "has_untracked_waste": legacy_waste,
        "gross_profit_vnd":str(gross) if gross is not None else None,
        "seller_net_revenue_vnd":recognized, "operating_profit_vnd":str(profit) if profit is not None else None,
        "margin_pct":str(margin.quantize(Decimal(".01"))) if margin is not None else None,
        "declared_expenses":dict(expenses) if expenses else None,
        "breakdown":list(breakdown.values()),
    }
