"""Supplier, lot and verified inventory costing API."""

import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.schemas import CART_INTEGER_MAX, CartPositiveInteger, InputDate
from app.services.inventory_service import business_date, require_batch_transition
from app.services import cod_service as cod, inventory_costing_service as costing
from app.models import FinancialCase, InventoryBatch, Order, OrderItem, Product, ProductVariant, Seller, SellerOrder, Shop, User

router = APIRouter(prefix="/seller/inventory-costing")
Ref = Annotated[str, Field(min_length=3, max_length=100)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Qty = Annotated[int, Field(strict=True, gt=0, le=1000000)]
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
    model_config = ConfigDict(str_strip_whitespace=True)
    variant_id: CartPositiveInteger
    supplier_id: CartPositiveInteger
    code: Annotated[str, Field(min_length=1, max_length=80)]
    quantity: Qty
    unit_cost: Money
    received_on: InputDate
    expires_on: InputDate | None = None
    sale_date: InputDate | None = None
    policy: Literal["FEFO", "LONG_LIFE"]
    evidence: Ref


class AdjustmentIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    action: Literal["COUNT_IN", "COUNT_OUT", "WASTE"]
    quantity: Qty
    evidence: Ref


class ReturnIn(BaseModel):
    batch_id: int
    quantity: Qty
    refund_case_id: Annotated[str | None, Field(min_length=32, max_length=32)] = None
    incident_event_id: int | None = None
    external_inspection_event_id: Annotated[int|None,Field(strict=True,gt=0,le=2147483647)] = None
    condition: Literal["GOOD", "DAMAGED", "EXPIRED", "UNSALEABLE"]
    evidence: Ref


class ExpensesIn(BaseModel):
    start: InputDate
    end: InputDate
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
    return costing.enabled(db)


def _require(db, user, shop_id):
    _shop(db, user, shop_id)
    if not _enabled(db):
        raise HTTPException(404, "Kho giá vốn chưa được triển khai tại môi trường này")


def _variant(db, shop_id, variant_id):
    value = db.scalar(select(ProductVariant).join(Product).where(
        Product.shop_id == shop_id, ProductVariant.id == variant_id).with_for_update(of=ProductVariant).execution_options(populate_existing=True))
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


def _lock_stock_request(db, shop_id, key, operation, actions):
    # Serialize a retried stock document even when its target has changed.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": f"inventory-{operation}:{shop_id}:{key}"})
    return db.scalar(text("""
        SELECT m.batch_id FROM inventory_movements m
        JOIN inventory_batches b ON b.id=m.batch_id
        JOIN product_variants v ON v.id=b.variant_id
        JOIN products p ON p.id=v.product_id
        WHERE p.shop_id=:shop AND m.request_key=:key AND m.action=ANY(:actions)
        LIMIT 1
    """), {"shop": shop_id, "key": key, "actions": actions})


def _prior(db, batch_id, key, action, quantity, evidence, item_id=None, disposition=None):
    row = db.execute(text("SELECT * FROM inventory_movements WHERE batch_id=:batch AND request_key=:key"),
                     {"batch": batch_id, "key": key}).mappings().first()
    if row and (row["action"], row["quantity"], row["evidence_ref"], row["order_item_id"], row["disposition"]) != (action, quantity, evidence, item_id, disposition):
        raise HTTPException(409, "Khóa yêu cầu đã dùng cho thao tác khác")
    return row


def _post(db, batch, user, key, action, quantity, evidence, item_id=None, disposition=None,
          *, refund_case_id=None, incident_event_id=None,external_inspection_event_id=None):
    # Keep legacy targets independent of the TEST-only external proof column.
    column=',external_inspection_event_id' if external_inspection_event_id is not None else ''
    value=',:external' if external_inspection_event_id is not None else ''
    movement_id = db.scalar(text(f"""
        INSERT INTO inventory_movements(batch_id,actor_id,order_item_id,action,quantity,evidence_ref,request_key,disposition,refund_case_id,incident_event_id{column})
        VALUES (:batch,:actor,:item,:action,:quantity,:proof,:key,:disposition,:refund,:incident{value}) RETURNING id
    """), {"batch": batch.id, "actor": user.id, "item": item_id, "action": action,
           "quantity": quantity, "proof": evidence, "key": key, "disposition":disposition,
           "refund":refund_case_id, "incident":incident_event_id,'external':external_inspection_event_id})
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
               b.quantity,b.available_quantity,b.wasted_quantity,b.status,b.sale_date,d.unit_cost,d.receipt_ref,d.shelf_policy,s.name AS supplier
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
    requested_batch = _lock_stock_request(db, shop_id, key, "receipt", ["RECEIPT"])
    variant = _variant(db, shop_id, payload.variant_id)
    today = business_date()
    expires = (payload.expires_on or LONG_LIFE_DATE) if payload.policy == "LONG_LIFE" else payload.expires_on
    if not expires:
        raise HTTPException(422, "Nhập hạn bảo quản cho lô FEFO.")
    try:
        received_at = datetime.combine(payload.received_on, datetime.min.time(), VN).astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError:
        raise HTTPException(422, "Ngày nhập nằm ngoài phạm vi lưu trữ.") from None
    batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant.id,
                                                   InventoryBatch.batch_code == payload.code))
    if requested_batch is not None and (batch is None or requested_batch != batch.id):
        raise HTTPException(409, "Khóa yêu cầu đã dùng cho lô khác.")
    if batch:
        prior = _prior(db, batch.id, key, "RECEIPT", payload.quantity, payload.evidence)
        details = db.execute(text("SELECT * FROM inventory_lot_details WHERE batch_id=:batch"),
                             {"batch": batch.id}).mappings().first()
        if (prior and details and details["supplier_id"] == payload.supplier_id and details["unit_cost"] == payload.unit_cost
                and details["shelf_policy"] == payload.policy and batch.expires_at == expires and batch.received_at == received_at and batch.sale_date==payload.sale_date):
            return {"id": prior["id"]}
        raise HTTPException(409, "Mã lô đã được dùng")
    if not variant.sku or payload.received_on > today or expires < today:
        raise HTTPException(422, "Kiểm tra SKU, ngày nhập và hạn bảo quản.")
    from app.services.inventory_service import validate_sale_date,InventoryReservationError
    try: validate_sale_date(variant,payload.sale_date,expires,today=today)
    except InventoryReservationError as exc: raise HTTPException(422,exc.message) from exc
    if payload.sale_date and payload.received_on>payload.sale_date:
        raise HTTPException(422,'Ngày nhập không được sau ngày bán của lô.')
    require_batch_transition(db, variant)
    supplier = db.scalar(text("SELECT id FROM inventory_suppliers WHERE id=:id AND shop_id=:shop AND active FOR SHARE"),
                         {"id": payload.supplier_id, "shop": shop_id})
    if supplier is None:
        raise HTTPException(404, "Nhà cung cấp không khả dụng")
    batch = InventoryBatch(variant_id=variant.id, sale_date=payload.sale_date, batch_code=payload.code, quantity=payload.quantity,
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
    prior_batch = _lock_stock_request(db, shop_id, key, "adjustment", ["COUNT_IN", "COUNT_OUT", "WASTE"])
    if prior_batch is not None and prior_batch != batch_id:
        raise HTTPException(409, "Khóa yêu cầu đã dùng để điều chỉnh lô khác.")
    batch = _batch(db, shop_id, batch_id)
    prior = _prior(db, batch.id, key, payload.action, payload.quantity, payload.evidence)
    if prior:
        return {"id": prior["id"]}
    if payload.action == "COUNT_IN":
        if batch.expires_at < business_date() or batch.status not in {"ACTIVE", "DEPLETED", "SALE_CLOSED"}:
            raise HTTPException(409, "Lô đóng hoặc quá hạn")
        if max(batch.quantity, batch.available_quantity) > CART_INTEGER_MAX - payload.quantity:
            raise HTTPException(409, "Tổng số lượng vượt giới hạn lưu trữ của lô.")
        batch.quantity += payload.quantity
        batch.available_quantity += payload.quantity
        batch.status = "SALE_CLOSED" if batch.sale_date and batch.sale_date < business_date() else "ACTIVE"
    else:
        if batch.available_quantity < payload.quantity:
            raise HTTPException(409, "Số lượng vượt tồn khả dụng")
        if payload.action == "WASTE" and batch.wasted_quantity > CART_INTEGER_MAX - payload.quantity:
            raise HTTPException(409, "Tổng hao hụt vượt giới hạn lưu trữ của lô.")
        batch.available_quantity -= payload.quantity
        if payload.action == "WASTE":
            batch.wasted_quantity += payload.quantity
        else:
            batch.quantity -= payload.quantity
        if batch.available_quantity == 0 and batch.status == "ACTIVE":
            batch.status = "DEPLETED"
    return _post(db, batch, user, key, payload.action, payload.quantity, payload.evidence)



@router.get("/{shop_id}/dispatches")
def dispatches(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    parcels = db.scalars(select(SellerOrder).where(SellerOrder.shop_id == shop_id,
        SellerOrder.status.in_(("CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP")))
        .order_by(SellerOrder.id.desc()).limit(60))
    result = []
    for parcel in parcels:
        job = parcel.delivery.job if parcel.delivery else None
        if not job or job.picked_up_at:
            continue
        lots = costing.allocation(db, parcel)
        if not lots:
            continue
        batches = {batch.id: batch.batch_code for batch in db.scalars(
            select(InventoryBatch).where(InventoryBatch.id.in_({lot["batch_id"] for lot in lots})))}
        result.append({"id": parcel.id, "confirmed": costing.confirmed(db, parcel.id) is not None,
                       "lots": [{**lot, "code": batches.get(lot["batch_id"])} for lot in lots]})
    return result


class PickupIn(BaseModel):
    lots: list[dict[str, int]] = Field(min_length=1, max_length=400)
    evidence: Ref


@router.put("/{shop_id}/dispatches/{parcel_id}")
def confirm_dispatch(shop_id: int, parcel_id: int, payload: PickupIn,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    order_id = select(SellerOrder.order_id).where(SellerOrder.id == parcel_id,
                                                 SellerOrder.shop_id == shop_id).scalar_subquery()
    parent = db.scalar(select(Order.id).where(Order.id == order_id).with_for_update())
    if parent is None:
        raise HTTPException(404, "Không tìm thấy kiện thuộc shop")
    from app.commercial_cod import require_order
    require_order(db, parent)
    parcel = db.get(SellerOrder, parcel_id)
    prior = costing.confirmed(db, parcel.id)
    if prior:
        if prior["allocation"] != payload.lots or prior["evidence_ref"] != payload.evidence:
            raise HTTPException(409, "Kiện đã xác nhận lô bằng chứng từ khác")
        return {"confirmed": True}
    job = parcel.delivery.job if parcel.delivery else None
    if (not job or job.picked_up_at or parcel.status not in {"CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP"}
            or payload.lots != costing.allocation(db, parcel)):
        raise HTTPException(409, "Lô hoặc số lượng không khớp phiếu soạn, hoặc kiện đã rời shop")
    costing.confirm(db, parcel.id, user.id, payload.evidence, payload.lots)
    db.commit()
    return {"confirmed": True}


def _return_proofs(db, parcel, payload,*,item_id=None):
    if parcel and getattr(parcel,'fulfillment_method','INTERNAL')=='EXTERNAL':
        from app.services.external_claims import validate_stock_return
        validate_stock_return(db,parcel,item_id,payload)
        return
    if getattr(payload,'external_inspection_event_id',None) is not None:raise HTTPException(409,'Không dùng chứng từ hãng ngoài cho kiện nội bộ.')
    if payload.condition=='UNSALEABLE':raise HTTPException(422,'Phân loại này chỉ dùng với biên bản hoàn qua hãng; kiện nội bộ dùng phân loại hiện hành.')
    job = parcel.delivery.job if parcel and parcel.delivery else None
    if not job or job.status not in {"FAILED", "DELIVERED"} or job.status != parcel.status:
        raise HTTPException(409, "Kiện chưa kết thúc")
    case = db.get(FinancialCase, payload.refund_case_id) if payload.refund_case_id else None
    if payload.refund_case_id and (not case or case.parcel_id != parcel.id or case.kind != "REFUND"
                                  or case.status != "APPLIED" or Decimal(case.details["goods"]) <= 0):
        raise HTTPException(409, "Hồ sơ hoàn tiền hàng chưa được duyệt cho kiện")
    if job.status == "DELIVERED":
        if not case or payload.incident_event_id:
            raise HTTPException(409, "Cần hồ sơ hoàn tiền hàng đã duyệt")
        return
    from app.api.routes import _incident_return_inspection

    inspection = _incident_return_inspection(job)
    if not inspection or inspection.id != payload.incident_event_id:
        raise HTTPException(409, "Cần xác nhận kiểm hàng trả của lần giao cuối")
    if payload.condition == 'GOOD' and (inspection.metadata_json or {}).get('condition') != 'GOOD':
        raise HTTPException(409, "Biên bản kiểm hàng chưa xác nhận hàng tốt để nhập tồn khả dụng")
    if case and case.details.get("failed_return") and case.details.get("return_check_id") == inspection.id:
        return
    if not case and parcel.order.payment and parcel.order.payment.method == "COD" and any(
        event.event_type in {cod.RETURN_RECEIVED, cod.ADMIN_RETURN_VERIFIED} for event in job.events
    ):
        return
    raise HTTPException(409, "Chờ quyết định hoàn tiền hoặc hoàn ứng. Hàng giữ để giao lại chưa nhập kho")


@router.post("/{shop_id}/returns/{item_id}")
def return_item(shop_id: int, item_id: int, payload: ReturnIn, key: Key,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    external=db.scalar(select(SellerOrder).join(OrderItem,(OrderItem.order_id==SellerOrder.order_id)&(OrderItem.shop_id==SellerOrder.shop_id))
        .where(OrderItem.id==item_id,SellerOrder.shop_id==shop_id,SellerOrder.fulfillment_method=='EXTERNAL'))
    if external:
        from app.services.external_claims import scope
        scope(db,user,external.id,write=True)  # Actor → parent before stock/request locks.
    prior_batch = _lock_stock_request(db, shop_id, key, "return", ["RETURN", "RETURN_WASTE"])
    if prior_batch is not None and prior_batch != payload.batch_id:
        raise HTTPException(409, "Khóa yêu cầu đã dùng để hoàn vào lô khác.")
    item_order = select(OrderItem.order_id).where(OrderItem.id == item_id, OrderItem.shop_id == shop_id).scalar_subquery()
    order = db.scalar(select(Order).where(Order.id == item_order).with_for_update())
    if not order:
        raise HTTPException(404, "Không tìm thấy dòng đơn thuộc shop")
    from app.commercial_cod import require_order
    require_order(db, order.id)
    item = db.get(OrderItem, item_id)
    parcel = db.scalar(select(SellerOrder).where(SellerOrder.order_id == order.id, SellerOrder.shop_id == shop_id))
    batch = _batch(db, shop_id, payload.batch_id)
    effective_condition=payload.condition
    if parcel and parcel.fulfillment_method=='EXTERNAL' and payload.external_inspection_event_id is not None and payload.condition=='GOOD':
        from app.services.external_claims import external_return_ready
        from app.external_shipping_models import ExternalClaimEvent
        if not external_return_ready(db):raise HTTPException(503,'Chứng từ nhập hàng hoàn chưa sẵn sàng; chưa điều chỉnh kho.')
        proof=db.get(ExternalClaimEvent,payload.external_inspection_event_id)
        verified=proof and proof.parcel_id==parcel.id and proof.action=='VERIFY_RETURN' and any(
            line['order_item_id']==item.id and line['batch_id']==batch.id and line['condition']=='GOOD' for line in proof.details['return_lines'])
        prior_movement=db.execute(text('SELECT disposition,external_inspection_event_id FROM inventory_movements WHERE batch_id=:batch AND request_key=:key'),dict(batch=batch.id,key=key)).first()
        if verified:
            if prior_movement and prior_movement.external_inspection_event_id==proof.id and prior_movement.disposition in {'GOOD','EXPIRED'}:
                effective_condition=prior_movement.disposition
            elif batch.expires_at<business_date():effective_condition='EXPIRED'
    action = "RETURN" if effective_condition == "GOOD" else "RETURN_WASTE"
    prior = _prior(db, batch.id, key, action, payload.quantity, payload.evidence, item.id, effective_condition)
    if prior:
        if (prior["refund_case_id"], prior["incident_event_id"]) != (payload.refund_case_id, payload.incident_event_id):
            raise HTTPException(409, "Khóa yêu cầu đã dùng cho hồ sơ khác")
        if prior.get('external_inspection_event_id')!=payload.external_inspection_event_id:raise HTTPException(409,'Khóa yêu cầu đã dùng cho biên bản kiểm hàng khác.')
        return {"id": prior["id"]}
    values = {"item": item.id, "batch": batch.id, "evidence": payload.evidence}
    if db.scalar(text("SELECT id FROM inventory_movements WHERE order_item_id=:item AND batch_id=:batch AND evidence_ref=:evidence"), values):
        raise HTTPException(409, "Chứng từ này đã nhập cho dòng hàng và lô")
    if not parcel:
        raise HTTPException(409, "Không tìm thấy kiện của dòng hàng")
    _return_proofs(db, parcel, payload,item_id=item_id)
    maximum = db.scalar(text("""
        SELECT quantity FROM inventory_issues WHERE order_item_id=:item AND batch_id=:batch
    """), values)
    already = db.scalar(text("""
        SELECT COALESCE(SUM(quantity),0) FROM inventory_movements
        WHERE order_item_id=:item AND batch_id=:batch AND action IN ('RETURN','RETURN_WASTE')
    """), values)
    if not maximum or already + payload.quantity > maximum:
        raise HTTPException(409, "Thiếu lô thực xuất đã xác nhận hoặc số hoàn vượt số đã xuất")
    if action == "RETURN":
        if batch.expires_at < business_date() or batch.status not in {"ACTIVE", "DEPLETED", "SALE_CLOSED"}:
            raise HTTPException(409, "Lô đóng hoặc hết hạn, cần ghi nhận hao hụt")
        if batch.available_quantity > CART_INTEGER_MAX - payload.quantity:
            raise HTTPException(409, "Tổng tồn khả dụng vượt giới hạn lưu trữ của lô.")
        batch.available_quantity += payload.quantity
        batch.status = "SALE_CLOSED" if batch.sale_date and batch.sale_date < business_date() else "ACTIVE"
    else:
        if batch.wasted_quantity > CART_INTEGER_MAX - payload.quantity:
            raise HTTPException(409, "Tổng hao hụt vượt giới hạn lưu trữ của lô.")
        batch.wasted_quantity += payload.quantity
    return _post(db, batch, user, key, action, payload.quantity, payload.evidence, item.id, effective_condition,
                 refund_case_id=payload.refund_case_id, incident_event_id=payload.incident_event_id,external_inspection_event_id=payload.external_inspection_event_id)


@router.post("/{shop_id}/expense-declarations")
def declare_expenses(shop_id: int, payload: ExpensesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require(db, user, shop_id)
    if not 0 < (payload.end - payload.start).days <= 366 or payload.end > business_date() + timedelta(days=1):
        raise HTTPException(422, "Chọn kỳ chi phí đã phát sinh")
    db.scalar(select(Shop.id).where(Shop.id == shop_id).with_for_update())
    values = {"shop":shop_id, "actor":user.id, **payload.model_dump()}
    if db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM inventory_period_expenses WHERE shop_id=:shop
           AND period_start < :end AND period_end > :start
           AND (period_start <> :start OR period_end <> :end))
    """), values):
        raise HTTPException(409, "Kỳ chi phí chồng lấn với bản khai đã ghi nhận")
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


from app.api.commercial_mis import _reporting_snapshot

@router.get("/{shop_id}/report")
@_reporting_snapshot
def report(shop_id: int, start: date, end: date, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services.inventory_costing_report import build

    _require(db, user, shop_id)
    if not 0 < (end - start).days <= 366:
        raise HTTPException(422, "Chọn kỳ báo cáo tối đa 366 ngày")
    return build(db, shop_id, start, end)


@router.get("/{shop_id}/report.csv")
def report_csv(shop_id: int, start: date, end: date, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    data = report(shop_id, start, end, user, db)
    output = io.StringIO(newline="")
    writer = csv.writer(output)

    def cell(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    writer.writerow(["Từ ngày", "Đến trước", "Loại", "Mã", "Tên", "Số bán", "Số hoàn", "Số hao hụt",
                     "Giá vốn VND", "Doanh số hàng VND", "Hao hụt VND"])
    for row in data["skus"]:
        writer.writerow([start, end, "SKU", cell(row["sku"]), cell(row["product"]), row["sold_units"],
                         row["returned_units"], row["waste_units"], row["cogs"] if row["known"] else None,
                         row["gross_sales"], row["waste_cost"] if row["waste_known"] else None])
    for row in data["suppliers"]:
        writer.writerow([start, end, "Nhà cung cấp", "", cell(row["name"]), row["units"], "", "",
                         row["cogs"] if row.get("known",True) else None, "", ""])
    writer.writerow([])
    writer.writerow(["Ngày VN", "Doanh thu Seller VND", "Lãi gộp VND"])
    writer.writerows((row["date"], row["revenue"], row["gross"]) for row in data["days"])
    writer.writerow([])
    writer.writerow(["Chỉ tiêu", "Giá trị VND"])
    for label,key in (("Doanh thu Seller sau hoàn","seller_net_revenue_vnd"),
                      ("Cước giao qua hãng thuộc Seller","carrier_freight_income_vnd"),
                      ("Chi phí hãng có chứng từ","carrier_invoice_cost_vnd"),
                      ("Phí giao cần đối chiếu tối thiểu","verified_seller_freight_floor_vnd"),
                      ("Giá vốn hàng bán","cogs_vnd"),("Lãi gộp","gross_profit_vnd"),
                      ("Hao hụt có giá vốn","recorded_waste_cost_vnd"),
                      ("Lợi nhuận sau chi phí","operating_profit_vnd")):
        writer.writerow([label,data.get(key)])
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="gia-von-va-ton-kho.csv"',"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})


@router.get("/{shop_id}/alerts")
def stock_alerts(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.services.inventory_costing_report import build

    _require(db, user, shop_id)
    today = business_date()
    since = today - timedelta(days=28)
    data = build(db, shop_id, since, today + timedelta(days=1))
    sales = {row["variant_id"]: row for row in data["skus"]}
    batches = db.execute(text("""
        SELECT v.id,v.sku,p.name,SUM(b.available_quantity) FILTER (WHERE b.expires_at>=:today) AS available,
               SUM(b.available_quantity) FILTER (WHERE b.expires_at>=:today AND b.expires_at<=:soon) AS expiring
        FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        WHERE p.shop_id=:shop AND b.status='ACTIVE' GROUP BY v.id,v.sku,p.name
    """), {"shop": shop_id, "today": today, "soon": today + timedelta(days=3)}).mappings()
    alerts = []
    for row in batches:
        counts = sales.get(row["id"], {})
        sold = max(0, counts.get("sold_units", 0) - counts.get("returned_units", 0))
        available = row["available"] or 0
        common = {"variant_id": row["id"], "sku": row["sku"], "product": row["name"],
                  "available": available, "sold_28d": sold}
        if row["expiring"]:
            alerts.append({**common, "code": "EXPIRING", "units": row["expiring"]})
        if sold >= 5 and available * 28 < sold * 3:
            alerts.append({**common, "code": "LOW_STOCK", "units": available})
        if sold <= 2 and available >= 10:
            alerts.append({**common, "code": "SLOW", "units": available})
        if counts.get("waste_units", 0):
            alerts.append({**common, "code": "WASTE", "units": counts["waste_units"]})
    if data["margin_pct"] is not None and data["margin_pct"] < 10:
        alerts.append({"code": "LOW_MARGIN", "margin_pct": data["margin_pct"]})
    return alerts[:60]
