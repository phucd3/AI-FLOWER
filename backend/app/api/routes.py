import asyncio
from collections import defaultdict
import ipaddress
import logging
import json
import hashlib
import secrets
import re
import unicodedata
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from math import ceil
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from uuid import UUID, uuid4
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, File, Form, UploadFile, Request, Response, Header, WebSocket, WebSocketDisconnect, Body, Query
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import and_, case, func, not_, or_, select, text, true, update
from sqlalchemy.orm import Session, object_session, selectinload
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from app.services import product_chat_policy
from app.auth import (
    ACADEMIC_SESSION, PENDING_REVIEW, SESSION_HEADER, SESSION_REPLACED, _session_from_token,
    create_token, current_user, hash_password, may_use_session, new_login_version, request_token,
    session_marker, session_user, set_academic_session, verify_password,
)
from app.academic_limits import limit_identity, limit_otp_delivery, proxy_authenticated, storefront_origin_matches
from app.contact_validation import address_text, contact_phone, person_name
from app.database import get_db, SessionLocal
from app.api import onboarding
from app.models import DeliveryQuoteRedemption
from app.models import User, CustomerAddress, EmailOtp, Seller, Shop, RoutingLocationApproval, DeliverySlot, DeliveryZone, DriverProfile, DriverLocation, DeliveryJob, DeliveryEvent, DeliveryPhoto, DriverEarning, Category, Product, ProductVariant, ProductOption, InventoryBatch, Wishlist, Cart, CartItem, Order, OrderItem, SellerOrder, AvailabilityCalendar, Payment, Delivery, Conversation, Message, Review, Voucher, VoucherRedemption, CheckoutRequest, OrderStatus, can_transition, Wallet, WalletTransaction, ALLOWED_PHOTO_EXTENSIONS, MIN_DELIVERY_PHOTOS
from app.models import FinancialCase, SellerFinanceEvent, DeliveryAppointment, DeliveryPackingSnapshot, SellerSettlement, ShopDeliveryClosure, VariantShippingProfile
from app.schemas import CART_INTEGER_MAX, CartPositiveInteger, DirectStockIn, MixedVoucherPlanId, ReceiptAmount, VoucherScheduleDateTime
from app.schemas import SellerProductOut
from app.schemas import RegisterIn, LoginIn, ResetPasswordIn, ProfileUpdateIn, ChangePasswordIn, UserOut, TokenOut, CategoryOut, ProductOut, CartItemIn, CartItemQuantityIn, CheckoutIn, CustomerAddressIn, CustomerAddressOut, OrderOut, AIChatMessageIn, AISearchIn, AIChatOut, AIProductCard, AIShopCard, ConversationCreateIn, MessageCreateIn, ProductMessageIn, QuoteCreateIn, MessageOut, ConversationOut, ShopOut, ShopUpsertIn, DeliverySlotsConfigIn, DeliveryZoneIn, DeliveryZoneOut, DeliveryZoneUpdateIn, DeliveryOut, DriverCreateIn, DriverStatusIn, DriverLocationIn, DeliveryOtpIn, ProductCreateIn, ProductUpdateIn, SellerOrderManageOut, SellerOrderItemManageOut, InventoryBatchIn, InventoryBatchOut, ReviewCreateIn, ReviewOut, VoucherCreateIn, VoucherOut, VoucherApplyOut, ProductAICopyIn, ProductAICopyOut, AdminAssignDriverIn, AdminJobStatusIn, FailedDeliveryAttemptIn, SellerCODCollectionReportIn, AdminCODCollectionReviewIn, AdminFailedReturnRefundIn, WalletOut, WalletTopupIn, WalletTransactionOut, AdminWalletOut
from app.services.wallet_service import get_or_create_wallet, topup_wallet, pay_with_wallet, refund_to_wallet, refund_seller_order_to_wallet, order_refund_filter, total_refunded
from app.services.seller_finance_service import SELLER_MOVEMENTS
from app.services import financial_reconciliation as finance_reconciliation
from app.services import cod_service as cod
from app.services import cod_failed_advance, commercial_loyalty, commercial_money, commercial_vouchers, finance_approval, inventory_costing_service
from app.services import review_service
from app.services import grab_webhook_log
from app.services import receipt_service
from app.services.catalog_sales import SalesMap, sales_view, verified_quantities, verified_sales_projection, verified_units_query
from app.services.catalog_search import matches as catalog_matches, parse_query as parse_catalog_query, relevance as catalog_relevance, suggestions as catalog_suggestions
from app.services.catalog_search import query_intent as catalog_query_intent, matches_constraints as catalog_constraints, FLOWER_LABELS
from app.services import operations_capabilities, seller_pickup
from app.services import carrier_voucher_stack, commercial_subsidies, limited_payos, loyalty_checkout, minimum_order_payable, mixed_voucher_reservations, shipping_voucher_orders, shipping_voucher_preview
from app.services import local_goods_vouchers, local_shipping_vouchers
from app.api.local_shipping_finance import router as local_shipping_finance_router
from app.api.receipts import router as receipt_router
from app.api.review_management import router as review_management_router
from app.services.order_state_service import InvalidOrderTransitionError, aggregate_order_status, update_order_status
from app.services.admin_summary_metrics import (
    COMPLETED_ORDER_STATUS,
    EXPECTED_PENDING_STATUS,
    EXPECTED_UNPAID_STATUS,
    VERIFIED_PAID_STATUS,
    aggregate_top_products,
    calculate_monetary_metrics,
)
from app.services.inventory_service import (
    business_date, has_open_variant_orders, require_batch_transition,
    InventoryReservationError,
    release_order_reservations,
    release_item_reservation,
    reserve_delivery_slot_capacity,
    sellable_stock,
    reserve_variant_capacity,
    reserve_variant_stock,
)
from app.services.delivery_zone_service import check_zone_eligibility, evaluate_zone_eligibility
from app.services.delivery_service import (
    DEFAULT_DELIVERY_SLOTS, DELIVERY_SLA, DeliveryValidationError, delivery_sla_window, delivery_window,
    normalize_slot, validate_commerce_status, validate_shop_delivery_hours,
)
from app.services.routing_location_service import (
    approval_revision, attest_legacy_location, is_payos_delivery, location_fingerprint, review_location,
    revoke_location_approval,
)
from app.services.location_proof_service import store_provider_approval
from app.services.delivery_job_status import ROUTING_REVIEW
from app.services.delivery_quote_service import (
    QUOTE_TTL, delivery_quote_digest, issue_delivery_quote, snapshot_distance_km, verified_delivery_quote, verified_delivery_quote_id,
)
from app.services.delivery_tariff_service import DeliveryTariffError, quote_delivery_fee, quote_parcel_fees
from app.services.parcel_pricing import parcel_metrics, shipping_profiles
from app.services.product_media import canonical_product_images, save_product_image
from app.services.road_distance_service import (
    RoadDistanceError,
    MotorcycleRouteProvider,
    get_road_distance_km,
)
from app.services.vietmap_road_distance import configured_road_provider
from app.services.image_search_service import MAX_IMAGE_BYTES, ImageSearchError, analyze_flower_image, analyze_flower_palette, color_keywords
from app.services.email_service import EmailDeliveryError, send_otp_email
from app.services.grabexpress_service import verify_signature as verify_grab_signature, webhook_fields as grab_webhook_fields
from app.services import delivery_attempts as attempts, dispatch_cutoff
from app.services.driver_service import (ACTIVE_JOB_STATUSES, TRANSITIONS, DriverWorkflowError, accept_job, begin_driver_search, _assign_locked_driver, standard_sla_window,
    begin_payos_review_return, complete_job, complete_job_with_photos, complete_failed_return, count_job_photos, customer_otp, dispatch_pickup_verified,
    _set_delivery_otp,
    ensure_delivery_job, prepare_live_dispatch, record_transition, reject_job, report_failed_delivery)
from app.services.delivery_geofence import (
    DELIVERY_PHOTO_MIN_DISTANCE_METERS, RECIPIENT_PHOTO_RADIUS_METERS, GeofenceValidationError,
    haversine_distance_meters, require_minimum_distance, require_recipient_proximity,
)
from app.config import settings
from app import commercial_cod
from app.password_policy import bcrypt_input_supported, new_password_error
from app.services.location_service import (calculate_distance_km,
    estimate_eta_with_provider as estimate_eta, express_eligibility, should_record_location_event)
from app.services.realtime_service import delivery_streams
from app.services.embedding_service import (EmbeddingProviderError, configured_embedding_provider,
    product_embedding_document, sanitize_embedding_text)
from app.services.ai_quantity_service import (QuantityRequirement, match_quantity_variants,
    parse_quantity_requirement)
from app.services.assistant_constraints import (MATERIAL_LABELS, WOMENS_DAY, budget_price, budget_scope,
    material_intent, numeric_delivery_date, without_numeric_dates, womens_day_occasion)
from app.services.vector_search_service import semantic_candidate_ids, upsert_product_embedding
from app.services import academic_gemini, commercial_vision
from app.services.vision_retrieval import describe_vision, rank_vision_matches
from app.api.payos_routes import router as payos_router
from app.services.payos_orders import (
    LINK_LIFETIME, checkout_amount_allowed, checkout_available as payos_checkout_available, slot_start, whole_vnd,
)
from app.commercial_runtime import order_origin
from app.services.payment_attempts import payos_attempt, payos_routing_quote, payos_schema_exists, record_payos_routing_quote
from app.services.payment_providers import PaymentProtocolError

router = APIRouter()
router.include_router(review_management_router)
router.include_router(receipt_router)
router.include_router(payos_router)
router.include_router(local_shipping_finance_router)
_demo_otp_sink: dict[tuple[str, str], tuple[str, datetime]] = {}
logger = logging.getLogger(__name__)


def _acquire_sqlite_write_lock(db: Session, message: str) -> None:
    """Serialize financial writes on SQLite, where SELECT FOR UPDATE is ignored."""
    if db.get_bind().dialect.name != "sqlite":
        return
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(409, message) from exc
DELIVERY_TOTAL_UNAVAILABLE = "DELIVERY_TOTAL_UNAVAILABLE"
MEDIA_DIR = settings.media_root.resolve()
SESSION_CHECK_SECONDS = 8
MAX_PRODUCT_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_PRODUCT_IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_PRODUCT_VIDEO_BYTES = 30 * 1024 * 1024
ALLOWED_PRODUCT_VIDEO_TYPES = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov"}

def _code_slug(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", "", plain.upper())[:16] or "SHOP"

def _ensure_shop_code(shop: Shop, db: Session) -> None:
    if shop.code:
        return
    db.flush()
    shop.code = f"SHOP-{_code_slug(shop.name)}-{shop.id:04d}"

def _new_order_code(order_id: int) -> str:
    return f"ORD-{order_id:08d}-{secrets.token_hex(2).upper()}"


def _road_distance_provider():
    return configured_road_provider(settings)


def _slot_departure(delivery_date: date, slot: str) -> datetime:
    start, _ = delivery_window(delivery_date, slot)
    return max(start, datetime.now(timezone.utc))


def _shop_road_estimate(shop: Shop, latitude: Decimal, longitude: Decimal, departure=None) -> tuple[Decimal, int]:
    return _road_estimate((shop.latitude, shop.longitude, latitude, longitude), departure)


def _road_estimate(points, departure=None, *, academic_preview=False) -> tuple[Decimal, int]:
    provider = (configured_road_provider(settings, reuse_academic_estimates=True) if academic_preview
                else _road_distance_provider())
    if isinstance(provider, MotorcycleRouteProvider):
        route = provider.route(*points, departure_at=departure)
        return route.distance_km, ceil(route.duration_seconds / 60) + settings.delivery_preparation_minutes
    distance = get_road_distance_km(*points, provider=provider)
    eta = estimate_eta(float(distance), settings.delivery_average_speed_kmh, settings.delivery_preparation_minutes)
    return distance, eta.estimated_minutes


def _distance_source() -> str:
    if settings.app_env.strip().lower() in {"demo", "academic_demo"} and settings.road_distance_provider.strip().casefold() == "simulated_demo":
        return "SIMULATED"
    return "ROAD"


def _delivery_stream_scope(db: Session, order_id: int, user: User) -> set[int] | None | bool:
    if user.role == "ADMIN":
        return None if db.scalar(select(Order.id).where(Order.id == order_id)) is not None else False
    if user.role == "CUSTOMER":
        return None if db.scalar(select(Order.id).where(Order.id == order_id, Order.customer_id == user.id)) is not None else False
    if user.role == "SELLER":
        seller_id = db.scalar(select(Seller.id).where(Seller.user_id == user.id))
        if not seller_id:
            return False
        delivery_ids = set(db.scalars(select(Delivery.id).join(SellerOrder).where(
            SellerOrder.order_id == order_id, SellerOrder.seller_id == seller_id,
        )).all())
        return delivery_ids or False
    if user.role == "DRIVER":
        profile_id = db.scalar(select(DriverProfile.id).where(DriverProfile.user_id == user.id))
        if not profile_id:
            return False
        delivery_ids = set(db.scalars(select(Delivery.id).join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
            .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id).where(
            SellerOrder.order_id == order_id, DeliveryJob.driver_id == profile_id,
            DeliveryJob.status.in_(ACTIVE_JOB_STATUSES) if settings.commercial_live else True,
        )).all())
        return delivery_ids or False
    return False


@router.websocket("/orders/{order_id}/delivery/stream")
async def delivery_stream(websocket: WebSocket, order_id: int):
    if settings.recovery_mode:
        await websocket.close(code=1013)
        return
    db = SessionLocal()
    try:
        protocols = [value.strip() for value in websocket.headers.get("sec-websocket-protocol", "").split(",")]
        token = next((value for value in protocols if value and value != "flowerai"), "")
        academic_stream = settings.self_hosted_academic_features_available
        if settings.protected_storefront:
            if not (proxy_authenticated(websocket.headers) and storefront_origin_matches(websocket)):
                await websocket.close(code=4403)
                return
            token = websocket.cookies.get(ACADEMIC_SESSION, "")
        if "flowerai" not in protocols or (academic_stream and protocols != ["flowerai"]):
            await websocket.close(code=4401)
            return
        if academic_stream:
            db.execute(text("SET TRANSACTION READ ONLY"))
        try:
            user = current_user(token, db)
        except HTTPException:
            await websocket.close(code=4401)
            return
        allowed_delivery_ids = _delivery_stream_scope(db, order_id, user)
        if allowed_delivery_ids is False:
            await websocket.close(code=4403)
            return
        def current_scope():
            with SessionLocal() as session:
                if academic_stream:
                    session.execute(text("SET TRANSACTION READ ONLY"))
                return _delivery_stream_scope(session, order_id, current_user(token, session))
        await delivery_streams.connect(order_id, websocket, allowed_delivery_ids, current_scope)
    finally:
        db.close()
    try:
        if settings.commercial_live:
            loop = asyncio.get_running_loop()
            next_check = loop.time() + SESSION_CHECK_SECONDS
            while True:
                try:
                    await asyncio.wait_for(websocket.receive_text(), timeout=max(0, next_check - loop.time()))
                except TimeoutError:
                    pass
                if loop.time() >= next_check:
                    try:
                        scope = await run_in_threadpool(current_scope)
                    except HTTPException as error:
                        await websocket.close(code=4409 if error.detail == SESSION_REPLACED else 4401)
                        break
                    if scope is False:
                        await websocket.close(code=4403)
                        break
                    next_check = loop.time() + SESSION_CHECK_SECONDS
        else:
            while True:
                await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await delivery_streams.disconnect(order_id, websocket)


def _publish_delivery_update(job: DeliveryJob, event_type: str = "delivery.updated") -> None:
    delivery = job.delivery
    seller_order = delivery.seller_order if delivery else None
    order = seller_order.order if seller_order else None
    driver = job.driver
    if not order:
        return
    share_location = driver is not None and (not settings.commercial_live or (
        job.status in ACTIVE_JOB_STATUSES and driver.status in {"AVAILABLE", "BUSY"}
    ))
    delivery_streams.publish(order.id, {
        "type": event_type, "order_id": order.id,
        "delivery_id": job.delivery_id, "job_id": job.id, "status": job.status,
        "latitude": float(driver.current_lat) if share_location and driver.current_lat is not None else None,
        "longitude": float(driver.current_lng) if share_location and driver.current_lng is not None else None,
        "location_updated_at": driver.location_updated_at.isoformat() if share_location and driver.location_updated_at else None,
    })


def _require_driver(user: User, db: Session, *, lock: bool = False) -> DriverProfile:
    if user.role != "DRIVER":
        raise HTTPException(403, "Cần quyền tài xế.")
    stmt = select(DriverProfile).where(DriverProfile.user_id == user.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    profile = db.scalar(stmt)
    if not profile:
        raise HTTPException(403, "Tài khoản chưa có hồ sơ tài xế.")
    if profile.status == "SUSPENDED":
        raise HTTPException(403, "Tài khoản tài xế đã bị khóa.")
    return profile


def _driver_job_payload(job: DeliveryJob, *, driver_view: bool = False) -> dict:
    delivery = job.delivery
    seller_order = delivery.seller_order if delivery else None
    order = seller_order.order if seller_order else None
    shop = delivery.shop if delivery else None
    pickup = seller_pickup.projected_address(delivery)
    active = job.status in ACTIVE_JOB_STATUSES
    share_location = not settings.commercial_live or (active and job.driver and job.driver.status in {"AVAILABLE", "BUSY"})
    share_recipient = not (settings.commercial_live and driver_view and not active)
    sla_start, sla_deadline = standard_sla_window(delivery) if delivery else (None, None)
    payment_review_return = False
    if (driver_view and settings.payos_limited_live_fulfillment_enabled and order
            and job.status in {'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER'} and job.picked_up_at
            and (job_session := object_session(job)) is not None):
        payment_review_return = limited_payos.paid_fulfillment_allowed(job_session, order.id, review_return=True)
    cod_data = cod.job_cod(job)
    if driver_view and cod_data and job.status == "DELIVERED" and settings.commercial_live:
        from app.services import local_shipping_remittance

        db = object_session(job)
        if db is not None:
            commerce = local_shipping_remittance.projection(db, job)
            if commerce is not None:
                cod_data["local_freight"] = commerce
    return {
        "attempt": 1 + sum(event.event_type == attempts.RETRY_EVENT for event in job.events),
        "id": job.id, "status": job.status, "delivery_id": job.delivery_id,
        "order_id": order.id if order else None, "order_code": order.order_code if order else None,
        "seller_order_id": seller_order.id if seller_order else None,
        "cod": cod_data,
        "payment_review_return": payment_review_return,
        "driver_id": job.driver_id, "assigned_at": job.assigned_at, "accepted_at": job.accepted_at,
        "picked_up_at": job.picked_up_at, "delivered_at": job.delivered_at,
        "delivery": {
            "dispatch_cutoff": dispatch_cutoff.projected_state(delivery),
            "type": delivery.delivery_type, "fee": delivery.delivery_fee,
            "sla_started_at": sla_start, "sla_deadline_at": sla_deadline,
            "sla_delivered_at": delivery.sla_delivered_at, "sla_breached": delivery.sla_breached,
            "route_eta_minutes": job.route_eta_minutes if share_location else None,
            "route_eta_at": job.route_eta_at if share_location else None,
            "date": delivery.delivery_date, "slot": delivery.time_slot,
            "status": delivery.status, "provider": delivery.provider,
            "recipient_name": delivery.recipient_name if share_recipient else None,
            "recipient_phone": delivery.recipient_phone if share_recipient else None,
            "address": delivery.address if share_recipient else None,
            "distance_km": delivery.distance_km, "eta_min": delivery.eta_min,
            "eta_max": delivery.eta_max,
            "city": delivery.shipping_city if share_recipient else None,
            "district": delivery.shipping_district if share_recipient else None,
            "latitude": delivery.recipient_latitude if share_recipient else None,
            "longitude": delivery.recipient_longitude if share_recipient else None,
            "photo_radius_meters": RECIPIENT_PHOTO_RADIUS_METERS if settings.commercial_live else None,
            "shop": {"id": shop.id, "name": shop.name,
                     **{key: pickup[key] if pickup else None for key in seller_pickup.LOCATION_FIELDS}}
                    if shop else None,
            "customer_id": order.customer_id if order and share_recipient else None,
        },
        "driver": ({"id": job.driver.id, "full_name": job.driver.full_name, "phone": job.driver.phone if share_location else "",
                    "vehicle_type": job.driver.vehicle_type, "vehicle_number": job.driver.vehicle_number,
                    "rating": job.driver.rating, "current_lat": job.driver.current_lat if share_location else None,
                    "current_lng": job.driver.current_lng if share_location else None,
                    "location_updated_at": job.driver.location_updated_at if share_location else None,
                    "status": job.driver.status} if job.driver else None),
        "location_status": job.location_status,
        "driver_location_status": job.driver_location_status if share_location else "LOCATION_UNAVAILABLE",
        "distance_km": delivery.distance_km if delivery else None,
        "eta_min": delivery.eta_min if delivery else None,
        "eta_max": delivery.eta_max if delivery else None,
        "events": [{"event_type": event.event_type, "from_status": event.from_status,
                    "to_status": event.to_status, "created_at": event.created_at}
                   for event in job.events],
    }


def _lock_job_order(db: Session, job_id: int) -> None:
    _acquire_sqlite_write_lock(db, "Another delivery or payment update is in progress")
    dispatch_cutoff.lock_order_for_job(db, job_id)
    commercial_cod.require_fulfillment_resource(db, 'job', job_id)


def _get_driver_job(db: Session, job_id: int, lock: bool = False, lock_order: bool = False) -> DeliveryJob:
    if lock_order or (lock and commercial_cod.guarded()):
        _lock_job_order(db, job_id)
    stmt = select(DeliveryJob).where(DeliveryJob.id == job_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    job = db.scalar(stmt)
    if not job:
        raise HTTPException(404, "Delivery job not found")
    return job


@router.post("/admin/drivers", status_code=201)
def admin_create_driver(payload: DriverCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if not bcrypt_input_supported(payload.password):
        raise HTTPException(422, "Mật khẩu tối đa 72 byte UTF-8 và không chứa ký tự NUL.")
    email = str(payload.email).lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "Email đã được đăng ký.")
    if db.scalar(select(DriverProfile.id).where(DriverProfile.phone == payload.phone)):
        raise HTTPException(409, "Phone is already registered")
    driver_user = User(full_name=payload.full_name, email=email, password_hash=hash_password(payload.password),
                       role="DRIVER", status="ACTIVE")
    try:
        db.add(driver_user)
        db.flush()
        profile = DriverProfile(user_id=driver_user.id, full_name=payload.full_name, phone=payload.phone,
                                vehicle_type=payload.vehicle_type, vehicle_number=payload.vehicle_number, status="OFFLINE")
        db.add(profile)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email hoặc số điện thoại đã được đăng ký.") from None
    db.refresh(profile)
    return {"id": profile.id, "user_id": profile.user_id, "full_name": profile.full_name,
            "phone": profile.phone, "status": profile.status}


@router.get("/drivers/me")
def driver_me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    return {"id": profile.id, "user_id": profile.user_id, "full_name": profile.full_name,
            "phone": profile.phone, "vehicle_type": profile.vehicle_type,
            "vehicle_number": profile.vehicle_number, "status": profile.status,
            "current_lat": profile.current_lat, "current_lng": profile.current_lng,
            "location_updated_at": profile.location_updated_at,
            "rating": profile.rating, "total_deliveries": profile.total_deliveries,
            "total_earnings": profile.total_earnings}


@router.get("/drivers/jobs")
def driver_jobs(history: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    if history:
        stmt = select(DeliveryJob).where(DeliveryJob.driver_id == profile.id, DeliveryJob.status.in_(
            ["DELIVERED", "CANCELLED", "FAILED", "EXPIRED"]))
    else:
        stmt = select(DeliveryJob).where(DeliveryJob.driver_id == profile.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES | {"DRIVER_ASSIGNED"}))
    jobs = db.scalars(stmt.order_by(DeliveryJob.updated_at.desc(), DeliveryJob.id.desc())).all()
    if not history and settings.commercial_live:
        jobs = [job for job in jobs if job.status != "DRIVER_ASSIGNED" or not dispatch_cutoff.dispatch_closed(job.delivery)]
    result = [_driver_job_payload(job, driver_view=True) for job in jobs]
    if history and settings.commercial_live:
        archived = db.scalars(select(DeliveryEvent).where(
            DeliveryEvent.event_type == attempts.RETRY_EVENT,
            DeliveryEvent.metadata_json["previous_driver_id"].as_integer() == profile.id)
            .order_by(DeliveryEvent.id.desc()).limit(100))
        for event in archived:
            metadata = event.metadata_json
            job = event.job
            result.append({"id": job.id, "archive_id": event.id, "status": "FAILED",
                           "attempt": sum(row.event_type == attempts.RETRY_EVENT and row.id <= event.id for row in job.events),
                           "delivery": {"date": metadata["previous"]["day"]}})
    return result


@router.get("/drivers/jobs/{job_id}")
def driver_job_detail(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id)
    if job.driver_id != profile.id or (job.status == "DRIVER_ASSIGNED" and dispatch_cutoff.dispatch_closed(job.delivery)):
        raise HTTPException(404, "Delivery job not found")
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/accept")
def driver_accept_job(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=settings.commercial_live)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    try:
        accept_job(db, job, profile, user.id)
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/reject")
def driver_reject_job(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=settings.commercial_live)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    try:
        next_driver = reject_job(db, job, profile, user.id, _road_distance_provider())
        if not next_driver and job.delivery:
            job.delivery.status = "WAITING_FOR_DRIVER"
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return {"status": job.status, "next_driver_assigned": next_driver is not None}


def _advance_driver_job(job_id: int, user: User, db: Session, expected: str, target: str,
                        delivery_status: str, event_type: str | None = None):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Delivery job not found")
    try:
        if job.status != expected:
            raise DriverWorkflowError("INVALID_TRANSITION", f"Expected {expected}, current state is {job.status}")
        if target == "PICKED_UP":
            if ((is_payos_delivery(job.delivery) or settings.road_distance_provider.strip().casefold() == "vietmap")
                    and not dispatch_pickup_verified(db, job, job.delivery)):
                raise DriverWorkflowError("PICKUP_UNVERIFIED", "Địa chỉ lấy hàng cần được vận hành xác minh lại")
            pickup_photo_count = _count_current_cycle_pickup_photos(db, job)
            if pickup_photo_count < MIN_DELIVERY_PHOTOS:
                raise DriverWorkflowError("PICKUP_PHOTOS_REQUIRED", f"Cần tải lên ít nhất {MIN_DELIVERY_PHOTOS} ảnh đơn hàng trước khi rời shop. Hiện có: {pickup_photo_count}/{MIN_DELIVERY_PHOTOS}.")
            _require_cod_advance(job)
        transition = record_transition(db, job, target, user.id, event_type=event_type)
        if settings.commercial_live and target == "ARRIVED_AT_CUSTOMER":
            _set_delivery_otp(job, timedelta(minutes=15))
        if target == "PICKED_UP":
            job.picked_up_at = _legacy_utc_now()
            parcel = job.delivery.seller_order
            if parcel is None or db.info.get('payos_pilot_fulfillment_order_id') != parcel.order_id:
                inventory_costing_service.record_pickup(db, parcel, transition)
            record_transition(db, job, "DRIVER_TO_CUSTOMER", user.id)
            if job.delivery and job.delivery.seller_order:
                job.delivery.seller_order.status = "DELIVERING"
        if job.delivery:
            job.delivery.status = delivery_status
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/arrived-shop")
def driver_arrived_shop(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _advance_driver_job(job_id, user, db, "DRIVER_TO_SHOP", "ARRIVED_AT_SHOP", "ARRIVED_AT_SHOP")


@router.post("/drivers/jobs/{job_id}/picked-up")
def driver_picked_up(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _advance_driver_job(job_id, user, db, "ARRIVED_AT_SHOP", "PICKED_UP", "PICKED_UP")


@router.post("/drivers/jobs/{job_id}/arrived-customer")
def driver_arrived_customer(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _advance_driver_job(job_id, user, db, "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "ARRIVED_AT_CUSTOMER")


@router.post("/drivers/jobs/{job_id}/complete")
def driver_complete_job(job_id: int, payload: dict | None = Body(default=None), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Require photo evidence and, for the commercial profile, customer confirmation by OTP."""
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Delivery job not found")
    try:
        latitude = payload.get("latitude") if isinstance(payload, dict) else None
        longitude = payload.get("longitude") if isinstance(payload, dict) else None
        distance_meters = _delivery_photo_distance(job, latitude, longitude)
        if settings.commercial_live:
            code = payload.get("otp") if isinstance(payload, dict) else None
            if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
                raise DriverWorkflowError("OTP_REQUIRED", "Cần mã giao hàng gồm 6 chữ số", 422)
            complete_job(db, job, profile, user.id, code)
        else:
            complete_job_with_photos(db, job, profile, user.id)
        db.add(DeliveryEvent(
            delivery_id=job.delivery_id,
            delivery_job_id=job.id,
            event_type="PHOTO_GEOFENCE_COMPLETED",
            from_status="ARRIVED_AT_CUSTOMER",
            to_status="DELIVERED",
            actor_user_id=user.id,
            metadata_json={"phase": "DELIVERY_COMPLETION", "latitude": float(latitude),
                           "longitude": float(longitude), "distance_meters": round(distance_meters, 3),
                           **_delivery_photo_distance_limit(),
                           "checked_at": _legacy_utc_now().isoformat()},
        ))
        parcel = job.delivery.seller_order if job.delivery else None
        if parcel and db.info.get('payos_pilot_fulfillment_order_id') != parcel.order_id:
            db.flush()
            commercial_loyalty.sync_order_award(db, parcel.order)
        db.commit()
    except GeofenceValidationError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    except DriverWorkflowError as exc:
        if settings.commercial_live and exc.code in {"OTP_INVALID", "OTP_LOCKED"}:
            db.commit()  # Persist a bad attempt before returning an error.
        else:
            db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/failed-attempt")
def driver_report_failed_attempt(job_id: int, payload: FailedDeliveryAttemptIn,
                                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    try:
        report_failed_delivery(db, job, profile, user.id, payload.reason_code, payload.contact_outcome)
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/complete-return")
def driver_complete_failed_return(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    try:
        complete_failed_return(db, job, profile, user.id)
        parcel = job.delivery.seller_order if job.delivery else None
        if parcel and db.info.get('payos_pilot_fulfillment_order_id') != parcel.order_id:
            db.flush()
            commercial_loyalty.sync_order_award(db, parcel.order)
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


@router.post("/drivers/jobs/{job_id}/review-return")
def driver_payos_review_return(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    profile = _require_driver(user, db, lock=True)
    try:
        begin_payos_review_return(db, job, profile, user.id)
        db.commit()
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    _publish_delivery_update(job)
    return _driver_job_payload(job, driver_view=True)


# ── Delivery photo storage ─────────────────────────────────────────────────────
_MEDIA_DIR = MEDIA_DIR / "delivery_photos"
_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

_ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
_MAX_PHOTO_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
_MAX_JOB_PHOTOS_PER_PHASE = 5
_IMAGE_FORMATS = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"), "WEBP": ("image/webp", ".webp")}


def _validated_photo(data: bytes, filename: str, content_type: str) -> tuple[str, str]:
    if not data or len(data) > _MAX_PHOTO_SIZE_BYTES:
        raise HTTPException(422, "Ảnh rỗng hoặc vượt quá giới hạn 10 MB.")
    try:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            image.verify()
            image_format = image.format
    except Exception:
        raise HTTPException(422, "Tệp tải lên không phải ảnh hợp lệ.")
    if image_format not in _IMAGE_FORMATS:
        raise HTTPException(422, "Chỉ chấp nhận ảnh JPG, PNG hoặc WebP.")
    actual_type, actual_ext = _IMAGE_FORMATS[image_format]
    supplied_type = (content_type or "").lower().split(";", 1)[0].strip()
    supplied_ext = Path(filename or "").suffix.lower()
    valid_extensions = {actual_ext, ".jpeg"} if image_format == "JPEG" else {actual_ext}
    if supplied_type == "image/jpg":
        supplied_type = "image/jpeg"
    if supplied_type and supplied_type != actual_type:
        raise HTTPException(422, "Định dạng nội dung không khớp với ảnh.")
    if supplied_ext and supplied_ext not in valid_extensions:
        raise HTTPException(422, "Phần mở rộng tệp không khớp với ảnh.")
    return actual_type, actual_ext


def _delivery_photo_distance(job: DeliveryJob, latitude, longitude) -> float:
    delivery = job.delivery
    if settings.commercial_live:
        if delivery is None or delivery.recipient_latitude is None or delivery.recipient_longitude is None:
            raise GeofenceValidationError("Đơn thiếu tọa độ điểm giao. Hãy liên hệ điều phối.")
        distance = haversine_distance_meters(
            latitude, longitude, delivery.recipient_latitude, delivery.recipient_longitude,
            destination_label="điểm giao",
        )
        require_recipient_proximity(distance)
        return distance

    shop = delivery.shop if delivery else None
    if not shop or shop.latitude is None or shop.longitude is None:
        raise GeofenceValidationError("Không có tọa độ điểm nhận hàng hợp lệ của shop.")
    distance = haversine_distance_meters(latitude, longitude, shop.latitude, shop.longitude)
    require_minimum_distance(distance)
    return distance


def _delivery_photo_distance_limit() -> dict:
    if settings.commercial_live:
        return {"reference": "RECIPIENT", "maximum_meters": RECIPIENT_PHOTO_RADIUS_METERS}
    return {"reference": "SHOP", "minimum_meters": DELIVERY_PHOTO_MIN_DISTANCE_METERS}


def _photo_phase(photo: DeliveryPhoto, job: DeliveryJob) -> str:
    for event in job.events or []:
        metadata = event.metadata_json or {}
        if event.event_type == "PHOTO_UPLOADED" and metadata.get("photo_id") == photo.id:
            phase = metadata.get("phase")
            if phase in {"PICKUP", "DELIVERY", "FAILED_CALL", "RETURN_TO_SHOP"}:
                return phase
    uploaded_at = photo.uploaded_at
    if job.assigned_at and uploaded_at and uploaded_at < job.assigned_at:
        if job.picked_up_at and uploaded_at > job.picked_up_at:
            return "DELIVERY"
        return "LEGACY"
    if job.picked_up_at and uploaded_at:
        return "PICKUP" if uploaded_at <= job.picked_up_at else "DELIVERY"
    return "PICKUP" if job.status == "ARRIVED_AT_SHOP" else "LEGACY"


def _is_pickup_upload(job: DeliveryJob) -> bool:
    return job.status == "ARRIVED_AT_SHOP"


def _count_current_cycle_pickup_photos(db: Session, job: DeliveryJob) -> int:
    return count_job_photos(db, job, "PICKUP")


def _photo_payload(photo: DeliveryPhoto) -> dict:
    job = photo.job
    photo_phase = _photo_phase(photo, job) if job else "LEGACY"
    return {
        "id": photo.id,
        "delivery_job_id": photo.delivery_job_id,
        "url": f"/api/v1/delivery-photos/{photo.id}/content",
        "original_filename": photo.original_filename,
        "content_type": photo.content_type,
        "file_size_bytes": photo.file_size_bytes,
        "uploaded_at": photo.uploaded_at.isoformat() if photo.uploaded_at else None,
        "driver_id": photo.driver_id,
        "phase": photo_phase,
        "available": not settings.commercial_live or attempts.photo_bytes_available(photo),
    }


@router.post("/drivers/jobs/{job_id}/photos", status_code=201)
async def driver_upload_photo(
    job_id: int,
    file: UploadFile = File(...),
    latitude: float | None = Form(default=None),
    longitude: float | None = Form(default=None),
    phase: str | None = Form(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    request_key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=8, max_length=80)] = None,
):
    """Upload proof for the current delivery attempt; serialize changes with job transitions."""
    profile = _require_driver(user, db)
    data = await file.read(_MAX_PHOTO_SIZE_BYTES + 1)
    job = _get_driver_job(db, job_id, lock=True)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    ct, ext = _validated_photo(data, file.filename or "", (file.content_type or "").lower())
    digest = hashlib.sha256(data).hexdigest() if request_key else None
    requested_phase = (phase or ("PICKUP" if _is_pickup_upload(job) else "DELIVERY")).strip().upper()
    if limited_payos.review_return_only.get() and requested_phase != 'RETURN_TO_SHOP':
        raise HTTPException(409, 'Đơn đang đối soát. Chỉ được tải ảnh bàn giao lại cho shop.')
    if request_key:
        prior = next((event.metadata_json for event in job.events if event.event_type == "PHOTO_UPLOADED"
                      and event.metadata_json.get("request_key") == request_key), None)
        if prior:
            photo = db.get(DeliveryPhoto, prior["photo_id"])
            current = attempts.current_pickup_photo if prior.get("phase") == "PICKUP" else attempts.current_photo
            if (not photo or not current(job, photo) or photo.driver_id != profile.id
                    or prior.get("sha256") != digest or phase and requested_phase != prior.get("phase")):
                raise HTTPException(409, "Mã gửi ảnh đã dùng cho ảnh khác hoặc lần giao đã đóng.")
            return _upload_result(db, job, photo, prior["phase"])
    if job.status not in {"ARRIVED_AT_SHOP", "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "RETURN_PENDING"}:
        raise HTTPException(409, f"Chỉ được tải ảnh tại shop hoặc trong luồng giao hàng. Trạng thái hiện tại: {job.status}")
    allowed_phases = {
        "ARRIVED_AT_SHOP": {"PICKUP"},
        "PICKED_UP": {"DELIVERY"},
        "DRIVER_TO_CUSTOMER": {"DELIVERY"},
        "ARRIVED_AT_CUSTOMER": {"DELIVERY", "FAILED_CALL"},
        "RETURN_PENDING": {"RETURN_TO_SHOP"},
    }.get(job.status, set())
    if requested_phase not in allowed_phases:
        raise HTTPException(409, "Ảnh không đúng giai đoạn hiện tại của chuyến giao.")
    if settings.commercial_live:
        uploaded = db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.delivery_job_id == job_id)).all()
        current = attempts.current_pickup_photo if requested_phase == "PICKUP" else attempts.current_photo
        total = sum(1 for photo in uploaded if current(job, photo) and _photo_phase(photo, job) == requested_phase)
        if total >= _MAX_JOB_PHOTOS_PER_PHASE:
            raise HTTPException(409, f"Mỗi bước được gửi tối đa {_MAX_JOB_PHOTOS_PER_PHASE} ảnh.")
    distance_meters = None
    if requested_phase == "DELIVERY":
        if not job.picked_up_at:
            raise HTTPException(409, "Đơn chưa được xác nhận lấy hàng; chưa thể tải ảnh giao hàng.")
        try:
            distance_meters = _delivery_photo_distance(job, latitude, longitude)
        except GeofenceValidationError as exc:
            raise HTTPException(409, str(exc))
    fname = f"job{job_id}_drv{profile.id}_{secrets.token_hex(8)}{ext}"
    dest = _MEDIA_DIR / fname
    photo = DeliveryPhoto(
        delivery_job_id=job_id,
        driver_id=profile.id,
        file_path=str(dest),
        original_filename=Path(file.filename or fname).name[:255],
        content_type=ct,
        file_size_bytes=len(data),
        uploaded_at=_legacy_utc_now(),
    )
    try:
        dest.write_bytes(data)
        db.add(photo)
        db.flush()
        db.add(DeliveryEvent(
            delivery_id=job.delivery_id,
            delivery_job_id=job.id,
            event_type="PHOTO_UPLOADED",
            from_status=job.status,
            to_status=job.status,
            actor_user_id=user.id,
            metadata_json={"photo_id": photo.id, "phase": requested_phase,
                           **({"request_key": request_key, "sha256": digest} if request_key else {}),
                           "latitude": float(latitude) if requested_phase == "DELIVERY" else None,
                           "longitude": float(longitude) if requested_phase == "DELIVERY" else None,
                           "distance_meters": round(distance_meters, 3) if distance_meters is not None else None,
                           **(_delivery_photo_distance_limit() if requested_phase == "DELIVERY" else {}),
                           "checked_at": photo.uploaded_at.isoformat()},
        ))
        db.flush()
    except Exception:
        db.rollback()
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to remove uncommitted delivery photo for job %s", job_id)
        raise
    # A connection loss during COMMIT can leave an unknown outcome. Keep the
    # bytes in that case, so a successfully committed proof stays readable.
    db.expire(job, ["events"])
    result = _upload_result(db, job, photo, requested_phase)
    db.commit()
    return result


def _upload_result(db, job, photo, phase):
    total = count_job_photos(db, job, phase)
    minimum = MIN_DELIVERY_PHOTOS if phase in {"PICKUP", "DELIVERY"} else 1
    return {**_photo_payload(photo), "total_photos": total, "phase": phase,
            "min_required": minimum, "ready_to_complete": total >= minimum}


@router.delete("/drivers/jobs/{job_id}/photos/{photo_id}", status_code=204)
def driver_delete_photo(
    job_id: int, photo_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Delete a photo before completing delivery."""
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    if settings.commercial_live:
        _require_driver(user, db, lock=True)
    photo = db.scalar(select(DeliveryPhoto).where(DeliveryPhoto.id == photo_id, DeliveryPhoto.delivery_job_id == job_id))
    if not photo or photo.driver_id != profile.id:
        raise HTTPException(404, "Photo not found")
    if not attempts.current_photo(job, photo):
        raise HTTPException(409, "Ảnh thuộc lần giao đã đóng")
    if db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id == job.id,
                 DeliveryEvent.event_type.in_((receipt_service.HANDOFF, receipt_service.PROPOSE)),
                 DeliveryEvent.metadata_json["photo_id"].as_integer() == photo.id).limit(1)):
        raise HTTPException(409, "Ảnh đang được lưu làm chứng từ bàn giao.")
    photo_phase = _photo_phase(photo, job)
    if job.status in {"DELIVERED", "FAILED", "CANCELLED", "EXPIRED"}:
        raise HTTPException(409, "Không thể xóa ảnh bằng chứng sau khi chuyến đã kết thúc.")
    if job.status == "RETURN_PENDING" and photo_phase == "FAILED_CALL":
        raise HTTPException(409, "Không thể xóa ảnh liên hệ sau khi đã bắt đầu trả hàng.")
    if photo_phase == "PICKUP" and job.picked_up_at:
        raise HTTPException(409, "Không thể xóa ảnh xác nhận hàng tại shop sau khi đã lấy hàng.")
    path = Path(photo.file_path).resolve()
    db.delete(photo)
    db.commit()
    if path.parent == _MEDIA_DIR.resolve():
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to remove unreferenced delivery photo %s", photo_id)
    return Response(status_code=204)


@router.get("/drivers/jobs/{job_id}/photos")
def driver_get_photos(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Get all delivery photos for a job (driver view)."""
    profile = _require_driver(user, db)
    job = _get_driver_job(db, job_id)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Delivery job not found")
    photos = db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.delivery_job_id == job_id).order_by(DeliveryPhoto.uploaded_at)).all()
    photos = [photo for photo in photos if photo.driver_id == profile.id and attempts.current_photo(job, photo)]
    phase = {"ARRIVED_AT_SHOP": "PICKUP", "RETURN_PENDING": "RETURN_TO_SHOP"}.get(job.status, "DELIVERY")
    payload = [_photo_payload(photo) for photo in photos]
    counts = {key: sum(photo["phase"] == key and photo["available"] for photo in payload)
              for key in ("PICKUP", "DELIVERY", "FAILED_CALL", "RETURN_TO_SHOP")}
    minimum = MIN_DELIVERY_PHOTOS if phase in {"PICKUP", "DELIVERY"} else 1
    return {
        "photos": payload,
        "total_photos": counts[phase],
        "pickup_photos": counts["PICKUP"],
        "delivery_photos": counts["DELIVERY"],
        "failed_call_photos": counts["FAILED_CALL"],
        "return_photos": counts["RETURN_TO_SHOP"],
        "min_required": minimum,
        "max_per_phase": _MAX_JOB_PHOTOS_PER_PHASE if settings.commercial_live else None,
        "ready_to_complete": counts[phase] >= minimum,
    }


@router.get("/orders/{order_id}/delivery-photos")
def customer_delivery_photos(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Customer view: proof-of-delivery photos for a completed order."""
    order = db.scalar(select(Order).where(Order.id == order_id))
    if not order:
        raise HTTPException(404, "Order not found")
    if order.customer_id != user.id:
        raise HTTPException(403, "Access denied")
    photo_rows = db.scalars(
        select(DeliveryPhoto)
        .join(DeliveryJob, DeliveryPhoto.delivery_job_id == DeliveryJob.id)
        .join(Delivery, DeliveryJob.delivery_id == Delivery.id)
        .join(SellerOrder, Delivery.seller_order_id == SellerOrder.id)
        .where(SellerOrder.order_id == order_id)
        .where(DeliveryJob.status == "DELIVERED")
        .where(DeliveryJob.picked_up_at.is_not(None), DeliveryPhoto.uploaded_at > DeliveryJob.picked_up_at)
        .order_by(DeliveryPhoto.uploaded_at)
    ).all()
    photos = [photo for photo in photo_rows if _photo_phase(photo, photo.job) == "DELIVERY"]
    return {"photos": [_photo_payload(p) for p in photos], "total_photos": len(photos)}


@router.get("/admin/delivery-jobs/{job_id}/photos")
def admin_delivery_photos(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Admin view: proof-of-delivery photos for a job."""
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin access required")
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id))
    if not job:
        raise HTTPException(404, "Delivery job not found")
    photos = db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.delivery_job_id == job_id).order_by(DeliveryPhoto.uploaded_at)).all()
    return {
        "photos": [_photo_payload(p) for p in photos],
        "total_photos": len(photos),
        "min_required": MIN_DELIVERY_PHOTOS,
    }


@router.get("/seller/delivery-jobs/{job_id}/photos")
def seller_delivery_photos(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller_id = db.scalar(select(Seller.id).where(Seller.user_id == user.id))
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id))
    delivery = db.scalar(select(Delivery).where(Delivery.id == job.delivery_id)) if job else None
    seller_order = db.scalar(select(SellerOrder).where(SellerOrder.id == delivery.seller_order_id)) if delivery else None
    if not seller_id or not seller_order or seller_order.seller_id != seller_id:
        raise HTTPException(404, "Delivery job not found")
    photos = db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.delivery_job_id == job_id).order_by(DeliveryPhoto.uploaded_at)).all()
    photos = [photo for photo in photos if _photo_phase(photo, job) != "FAILED_CALL"]
    return {"photos": [_photo_payload(photo) for photo in photos], "total_photos": len(photos)}


def _require_cod_advance(job: DeliveryJob) -> None:
    amounts = cod.job_cod(job)
    if amounts and Decimal(amounts["goods_amount"]) > 0 and not amounts["advance_reported"]:
        raise HTTPException(409, "Cần ghi nhận tiền hoa đã ứng cho shop trước khi lấy hàng")


async def _save_cod_report(db, job, user, event_type, metadata, evidence_file, status="PENDING_ADMIN_REVIEW", *,
                           prefetched=None):
    commercial_cod.require_resource(db, 'job', job.id)
    if cod.report_state(job.events, event_type) in {"PENDING", "APPROVED"}:
        raise HTTPException(409, "Đã có chứng từ đang chờ duyệt hoặc đã được duyệt")
    data = await evidence_file.read(_MAX_PHOTO_SIZE_BYTES + 1) if prefetched is None else prefetched
    media_type, extension = _validated_photo(data, evidence_file.filename or "", evidence_file.content_type or "")
    path = _MEDIA_DIR / f"cod_{job.id}_{secrets.token_hex(12)}{extension}"
    try:
        path.write_bytes(data)
        event = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=event_type,
                              from_status=job.status, to_status=job.status, actor_user_id=user.id,
                              metadata_json={**metadata, "seller_order_id": job.delivery.seller_order_id,
                                             "evidence_file_path": str(path), "evidence_content_type": media_type,
                                             "evidence_size_bytes": len(data)})
        db.add(event)
        db.flush()
        report_id = event.id
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    try:
        db.commit()
    except Exception:
        # A connection failure can occur after the server committed. Never
        # delete a possibly committed proof merely because the response was lost.
        db.rollback()
        try:
            committed = db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.id == report_id,
                DeliveryEvent.metadata_json["evidence_file_path"].as_string() == str(path)))
        except Exception:
            committed = True  # Ambiguous: preserve bytes for reconciliation.
        if not committed:
            path.unlink(missing_ok=True)
        raise
    return {"report_id": report_id, "status": status}


async def _driver_cod_handoff(job_id, amount, evidence_file, user, db, event_type):
    profile = _require_driver(user, db)
    evidence = await evidence_file.read(_MAX_PHOTO_SIZE_BYTES + 1)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if settings.commercial_live:
        profile = _require_driver(user, db, lock=True)
    if job.driver_id != profile.id:
        raise HTTPException(404, "Delivery job not found")
    amounts = cod.job_cod(job)
    if amounts is None:
        raise HTTPException(409, "Chỉ áp dụng với đơn COD")
    advance = event_type == cod.DRIVER_ADVANCE
    if amounts["return_reported"]:
        raise HTTPException(409, "Shop đã ghi nhận trả khoản ứng cho tài xế")
    allowed = {"ARRIVED_AT_SHOP"} if advance else {"DELIVERED"}
    if advance and amounts["advance_state"] == "REJECTED":
        allowed.update({"PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "DELIVERED"})
    if job.status not in allowed:
        raise HTTPException(409, "Chứng từ không phù hợp với trạng thái giao hàng")
    expected = Decimal(amounts["goods_amount"] if advance else amounts["total"])
    if not amount.is_finite() or amount != expected or amount <= 0:
        raise HTTPException(422, "Số tiền phải bằng đúng khoản ứng cho shop hoặc tổng tiền thu của khách")
    return await _save_cod_report(db, job, user, event_type, {
        "kind": "DRIVER_ADVANCE" if advance else "DRIVER_COLLECTION", "outcome": "COLLECTED",
        "reason_code": "FULL_AMOUNT_COLLECTED", "amount": str(amount), "expected_amount": str(expected),
        "goods_amount": amounts["goods_amount"], "delivery_fee": amounts["delivery_fee"],
    }, evidence_file, prefetched=evidence)


@router.post("/drivers/jobs/{job_id}/cod-advance", status_code=201)
async def driver_cod_advance(job_id: int, amount: Annotated[ReceiptAmount, Form()], evidence_file: UploadFile = File(...),
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    return await _driver_cod_handoff(job_id, amount, evidence_file, user, db, cod.DRIVER_ADVANCE)


@router.post("/drivers/jobs/{job_id}/cod-collection", status_code=201)
async def driver_cod_collection(job_id: int, amount: Annotated[ReceiptAmount, Form()], evidence_file: UploadFile = File(...),
                                user: User = Depends(current_user), db: Session = Depends(get_db)):
    return await _driver_cod_handoff(job_id, amount, evidence_file, user, db, cod.COLLECTION)


@router.post("/seller/orders/{seller_order_id}/cod-collection/report", status_code=201)
async def seller_report_cod_collection(
    seller_order_id: int,
    amount: Annotated[ReceiptAmount, Form()],
    outcome: Literal["COLLECTED", "NOT_COLLECTED"] = Form(...),
    reason_code: Literal["FULL_AMOUNT_COLLECTED", "RECIPIENT_DID_NOT_PAY", "PARTIAL_AMOUNT", "OTHER"] = Form(...),
    evidence_file: UploadFile = File(...),
    note: Annotated[str, Form(max_length=300)] = "",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    _acquire_sqlite_write_lock(db, "Another COD report is being submitted; retry after it finishes")
    seller = _seller_for_user(user, db)
    db.scalar(select(Order.id).join(SellerOrder, SellerOrder.order_id == Order.id)
              .where(SellerOrder.id == seller_order_id, SellerOrder.seller_id == seller.id)
              .with_for_update(of=Order))
    seller_order = db.scalar(select(SellerOrder).options(
        selectinload(SellerOrder.delivery).selectinload(Delivery.job),
        selectinload(SellerOrder.order).selectinload(Order.payment),
    ).where(SellerOrder.id == seller_order_id).with_for_update())
    if not seller_order or seller_order.seller_id != seller.id:
        raise HTTPException(404, "Seller order not found")
    delivery = seller_order.delivery
    job = delivery.job if delivery else None
    order = seller_order.order
    payment = order.payment if order else None
    if not job or job.status not in {"ARRIVED_AT_SHOP", "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "DELIVERED", "RETURN_PENDING", "FAILED"}:
        raise HTTPException(409, "Tài xế chưa tới shop để ứng tiền hoa")
    if not payment or payment.method != "COD" or payment.status == "CANCELLED":
        raise HTTPException(409, "This order is not awaiting COD collection review")
    if any(event.event_type == cod.RETURN_PAID for event in job.events):
        raise HTTPException(409, "Shop đã ghi nhận trả khoản ứng cho tài xế")
    allocated_amount = Decimal(seller_order.subtotal or 0)
    if not amount.is_finite() or amount < 0 or amount > allocated_amount or amount != amount.quantize(Decimal("0.01")):
        raise HTTPException(422, "Số tiền không hợp lệ")
    commercial_money.require_whole_for_order(db, order.id, amount)
    if outcome == "COLLECTED":
        if amount <= 0 or amount > allocated_amount:
            raise HTTPException(422, "Collected amount must be greater than zero and no more than the amount allocated to this SellerOrder")
        if amount == allocated_amount and reason_code != "FULL_AMOUNT_COLLECTED":
            raise HTTPException(422, "A full collection requires the full-amount reason")
        if amount < allocated_amount and reason_code != "PARTIAL_AMOUNT":
            raise HTTPException(422, "A partial collection requires the partial-amount reason")
    elif reason_code == "FULL_AMOUNT_COLLECTED" or amount != Decimal("0"):
        raise HTTPException(422, "A not-collected report requires a reason and a zero collected amount")

    return await _save_cod_report(db, job, user, cod.SELLER_RECEIPT, {
        "kind": "SELLER_ADVANCE_RECEIPT", "outcome": outcome, "reason_code": reason_code,
        "amount": str(amount), "expected_amount": str(allocated_amount), "note": note.strip(),
    }, evidence_file)


async def _return_advance(db, job, user, amount, evidence_file, *, confirm, prefetched):
    if cod_failed_advance.direct_return_blocked(db, job.id):
        raise HTTPException(409, "Khoản ứng đang được Admin xử lý hoặc đã được Admin hoàn")
    state = cod.job_cod(job)
    if not state or not state["return_due"]:
        raise HTTPException(409, "Chưa có khoản ứng cần hoàn tại shop hoặc đã đối soát xong")
    if job.status != "ARRIVED_AT_SHOP" and count_job_photos(db, job, "RETURN_TO_SHOP") < 1:
        raise HTTPException(409, "Cần ảnh bàn giao hoa tại shop")
    if confirm != state["return_reported"]:
        raise HTTPException(409, "Kiểm tra lại bước shop ghi nhận trả tiền ứng")
    if not amount.is_finite() or amount != Decimal(state["return_amount"]):
        raise HTTPException(422, "Số tiền phải khớp với khoản ứng đã ghi nhận")
    metadata = {"amount": str(amount), "driver_id": job.driver_id}
    if confirm:
        receipt = next(e for e in job.events if e.event_type == cod.RETURN_PAID)
        metadata["seller_return_event_id"] = receipt.id
    return await _save_cod_report(db, job, user, cod.RETURN_RECEIVED if confirm else cod.RETURN_PAID,
                                  metadata, evidence_file, "SETTLED" if confirm else "AWAITING_DRIVER",
                                  prefetched=prefetched)


@router.post("/seller/orders/{seller_order_id}/cod-advance-return", status_code=201)
async def seller_return_cod_advance(seller_order_id: int, amount: Annotated[ReceiptAmount, Form()],
                                    evidence_file: UploadFile = File(...), user: User = Depends(current_user),
                                    db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    job_id = db.scalar(select(DeliveryJob.id).join(Delivery).join(SellerOrder)
                       .where(SellerOrder.id == seller_order_id, SellerOrder.seller_id == seller.id))
    if job_id is None:
        raise HTTPException(404, "Không tìm thấy kiện của shop")
    evidence = await evidence_file.read(_MAX_PHOTO_SIZE_BYTES + 1)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    return await _return_advance(db, job, user, amount, evidence_file, confirm=False, prefetched=evidence)


@router.post("/drivers/jobs/{job_id}/cod-advance-return-confirm", status_code=201)
async def driver_confirm_cod_advance_return(job_id: int, amount: Annotated[ReceiptAmount, Form()],
                                            evidence_file: UploadFile = File(...), user: User = Depends(current_user),
                                            db: Session = Depends(get_db)):
    driver = _require_driver(user, db)
    evidence = await evidence_file.read(_MAX_PHOTO_SIZE_BYTES + 1)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if settings.commercial_live:
        driver = _require_driver(user, db, lock=True)
    if job.driver_id != driver.id:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    return await _return_advance(db, job, user, amount, evidence_file, confirm=True, prefetched=evidence)


class FailedAdvanceAction(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    action: Literal["REQUEST", "APPROVE", "REJECT", "PAYMENT_REPORT", "PAYMENT_VERIFY", "PAYMENT_REJECT",
                    "RECOVERY_REPORT", "RECOVERY_VERIFY", "RECOVERY_REJECT"]
    reason: Annotated[str, Field(min_length=5, max_length=300)]
    evidence: Annotated[str, Field(min_length=5, max_length=100)]
    reference: Annotated[str | None, Field(min_length=5, max_length=100)] = None
    amount: Annotated[Decimal | None, Field(gt=0, max_digits=14, decimal_places=2)] = None
    failed_fee: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)] = None
    seller_fee: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)] = None
    driver_fee: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)] = None
    platform_fee: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)] = None
    policy: Annotated[str | None, Field(min_length=5, max_length=100)] = None


def _failed_advance_proofs(job, *, check_files=False):
    state = cod.job_cod(job)
    if (job.status != "FAILED" or not state or not state["return_due"] or state["return_reported"]
            or state["collection_state"] in {"PENDING", "APPROVED"}):
        return None
    reports = []
    for kind in (cod.DRIVER_ADVANCE, cod.SELLER_RECEIPT):
        report = max((event for event in job.events if event.event_type == kind),
                     key=lambda event: event.id, default=None)
        if (not report or cod.report_state(job.events, kind) != "APPROVED"
                or report.metadata_json.get("outcome") != "COLLECTED"):
            return None
        reports.append(report)
    driver, seller = reports
    try:
        amount = cod.collection_amount(driver.metadata_json)
        seller_amount = cod.collection_amount(seller.metadata_json)
    except HTTPException:
        return None
    parcel = job.delivery.seller_order
    driver_user_id = job.driver.user_id if job.driver else None
    inspection = _incident_return_inspection(job)
    photo = next((photo for photo in job.photos if inspection
                  and photo.id == inspection.metadata_json.get("photo_id")
                  and attempts.current_photo(job, photo) and _photo_phase(photo, job) == "RETURN_TO_SHOP"), None)
    if (not photo or inspection.actor_user_id != parcel.shop.seller.user_id
            or not driver_user_id or driver.actor_user_id != driver_user_id
            or seller.actor_user_id != parcel.shop.seller.user_id or seller_amount != amount
            or amount > parcel.subtotal):
        return None
    if check_files:
        for report in reports:
            _cod_evidence_response(report)
        path = Path(photo.file_path).resolve()
        if path.parent != _MEDIA_DIR.resolve() or not path.is_file():
            raise HTTPException(409, "Không đọc được ảnh trả hàng")
    return {"principal": str(amount), "driver_id": job.driver_id, "seller_id": parcel.seller_id,
            "driver_proof_id": driver.id, "seller_proof_id": seller.id,
            "return_photo_id": photo.id, "return_inspection_id": inspection.id}


def _allow_failed_advance(db, user):
    if not finance_reconciliation.enabled() or not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền tài chính để đối soát hoàn ứng")
    if not cod_failed_advance.enabled(db):
        raise HTTPException(404, "Chưa triển khai đối soát hoàn ứng")


@router.get("/admin/cod-failed-advance")
def admin_failed_advances(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _allow_failed_advance(db, user)
    jobs = db.scalars(select(DeliveryJob).join(Delivery).join(SellerOrder).join(Order).join(Payment)
        .where(Payment.method == "COD", or_(DeliveryJob.status == "FAILED", DeliveryJob.id.in_(
            text("SELECT DISTINCT job_id FROM cod_failed_advance_events"))))
        .order_by(DeliveryJob.id.desc())).all()
    result = []
    for job in jobs:
        rows = cod_failed_advance.events(db, job.id)
        proof = _failed_advance_proofs(job) if not rows else None
        if rows or proof:
            result.append({"job_id": job.id, "parcel_id": job.delivery.seller_order_id,
                           "shop_name": job.delivery.seller_order.shop.name,
                           "driver_name": job.driver.full_name if job.driver else None,
                           **cod_failed_advance.summary_for_job(db, job.id, rows), "proof": proof, "history": rows})
    return result


@router.post("/admin/cod-failed-advance/{job_id}", dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_record_failed_advance(job_id: int, payload: FailedAdvanceAction,
                                key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80)],
                                user: User = Depends(current_user), db: Session = Depends(get_db)):
    _allow_failed_advance(db, user)
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    w04 = False
    if settings.finance_ui_w04_test_enabled:
        from app.services import wallet_refund_w04, payment_policy

        w04 = wallet_refund_w04.enabled(db)
        if w04:
            payment_policy.lock_exposure(db)
    rows = cod_failed_advance.events(db, job.id)
    inputs = payload.model_dump(mode="json")
    prior = next((row for row in rows if row["request_key"] == key), None)
    if prior:
        if prior["actor_id"] != user.id or prior["details"]["inputs"] != inputs:
            raise HTTPException(409, "Khóa yêu cầu đã dùng cho thao tác khác")
        return {"id": prior["id"]}
    commercial_money.require_whole_for_order(db, job.delivery.seller_order.order_id, *(
        value for value in (payload.amount, payload.failed_fee, payload.seller_fee, payload.driver_fee,
                            payload.platform_fee) if value is not None
    ))
    state = cod_failed_advance.summary_for_job(db, job.id, rows)
    action = payload.action
    details = {"inputs": inputs}
    reference = None
    if action == "REQUEST":
        proof = _failed_advance_proofs(job, check_files=True)
        if not proof or state["status"] not in {"ELIGIBLE", "REJECT"}:
            raise HTTPException(409, "Cần ứng tiền, xác nhận shop giữ khoản ứng và hàng trả đã kiểm")
        parts = (payload.seller_fee, payload.driver_fee, payload.platform_fee)
        if (not payload.policy or payload.failed_fee is None or None in parts
                or sum(parts) != payload.failed_fee):
            raise HTTPException(422, "Chọn chính sách và phân bổ đủ phí giao thất bại")
        finance_approval.enforce_limit(Decimal(proof["principal"]))
        details.update(proof)
    else:
        current = state["events"][-1] if state["events"] else None
        request = state["events"][0] if current else None
        transitions = {
            "APPROVE": {"REQUEST"}, "REJECT": {"REQUEST"},
            "PAYMENT_REPORT": {"APPROVE", "PAYMENT_REJECT"}, "PAYMENT_VERIFY": {"PAYMENT_REPORT"},
            "PAYMENT_REJECT": {"PAYMENT_REPORT"},
            "RECOVERY_REPORT": {"PAYMENT_VERIFY", "WALLET_REIMBURSED", "RECOVERY_VERIFY", "RECOVERY_REJECT"},
            "RECOVERY_VERIFY": {"RECOVERY_REPORT"}, "RECOVERY_REJECT": {"RECOVERY_REPORT"},
        }
        if state["status"] not in transitions[action]:
            raise HTTPException(409, "Hồ sơ không ở bước phù hợp")
        if action in {"APPROVE", "REJECT", "PAYMENT_VERIFY", "PAYMENT_REJECT", "RECOVERY_VERIFY", "RECOVERY_REJECT"}:
            if (finance_approval.requires_distinct(user.id, current["actor_id"])
                    or (action == "PAYMENT_VERIFY" and finance_approval.requires_distinct(user.id, request["actor_id"]))):
                raise HTTPException(403, "Người lập hồ sơ hoặc báo giao dịch không được tự xác minh")
        if action in {"APPROVE", "PAYMENT_REPORT", "PAYMENT_VERIFY"}:
            proof = _failed_advance_proofs(job, check_files=True)
            if not proof or any(request["details"][name] != value for name, value in proof.items()):
                raise HTTPException(409, "Chứng từ đã thay đổi, cần đối soát lại")
        if action in {"PAYMENT_REPORT", "RECOVERY_REPORT"}:
            reference = payload.reference.casefold() if payload.reference else None
            if not reference or payload.amount is None:
                raise HTTPException(422, "Nhập mã giao dịch và số tiền thực tế")
            finance_approval.enforce_limit(payload.amount)
            maximum = (Decimal(state["principal"]) - Decimal(state.get("driver_wallet_reimbursed", "0"))
                       if action == "PAYMENT_REPORT" else Decimal(state["seller_debt"]))
            if payload.amount > maximum or (action == "PAYMENT_REPORT" and payload.amount != maximum):
                raise HTTPException(422, "Số tiền không khớp khoản ứng hoặc vượt công nợ")
            details["amount"] = str(payload.amount)
        if action in {"PAYMENT_VERIFY", "RECOVERY_VERIFY"}:
            if (settings.financial_ledger_w03_test_enabled and action == "RECOVERY_VERIFY"
                    and Decimal(current["details"]["amount"]) > Decimal(state["seller_debt"])):
                raise HTTPException(409, "Công nợ COD đã được xử lý qua sổ vốn Seller")
            details["amount"] = current["details"]["amount"]
            details["movement_event_id"] = current["id"]
        details["request_id"] = request["id"]
    event_id = cod_failed_advance.append(db, job.id, user.id, key, action, reference, details)
    if action == "PAYMENT_VERIFY":
        if w04:
            from app.services import financial_ledger_w03

            parcel = job.delivery.seller_order
            financial_ledger_w03.post(db,"DRIVER_COD_EXTERNAL_RETURN",event_id,"COD_ADVANCE_PAYABLE","BANK",
                                      Decimal(details["amount"]),subject=job.driver.user_id,order_id=parcel.order_id,
                                      parcel_id=parcel.id,actor=user.id)
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
            event_type=cod.ADMIN_RETURN_VERIFIED, actor_user_id=user.id, from_status=job.status,
            to_status=job.status, metadata_json={"reimbursement_id": event_id, "amount": details["amount"]}))
    if action != "PAYMENT_VERIFY":
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
            event_type="COD_FAILED_ADVANCE_UPDATED", actor_user_id=user.id, from_status=job.status,
            to_status=job.status, metadata_json={"reimbursement_id": event_id, "action": action}))
    db.commit()
    return {"id": event_id}


@router.get("/notifications/delivery-incidents")
def delivery_incident_notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live:
        return []
    audience = {
        "CUSTOMER": Order.customer_id == user.id,
        "SELLER": Seller.user_id == user.id,
        "DRIVER": DriverProfile.user_id == user.id,
        "ADMIN": True,
    }.get(user.role, False)
    event_types = {
        "INCIDENT_REQUEST": "Đã gửi yêu cầu xử lý giao hàng",
        "INCIDENT_REQUEST_REVIEWED": "Đã cập nhật yêu cầu xử lý giao hàng",
        "INCIDENT_SCHEDULE_PROPOSED": "Có lịch giao mới cần xem xét",
        "INCIDENT_SCHEDULE_ACCEPTED": "Khách đã xác nhận lịch giao",
        "FAILED_DELIVERY_RETURNED": "Kiện đã được bàn giao lại cho shop",
        "INCIDENT_RETURN_INSPECTED": "Shop đã kiểm tra hàng trả",
        "DELIVERY_RETRY_STARTED": "Đã bắt đầu lần giao lại",
        "FAILED_RETURN_REFUNDED": "Đã ghi nhận hoàn tiền",
        cod.RETURN_RECEIVED: "Tài xế đã xác nhận nhận lại khoản ứng",
        cod.ADMIN_RETURN_VERIFIED: "Admin đã xác minh khoản hoàn ứng",
        "COD_FAILED_ADVANCE_UPDATED": "Đã cập nhật hồ sơ đối soát khoản ứng",
    }

    def scope(stmt):
        return (stmt.join(Order, Order.id == SellerOrder.order_id)
                .join(Seller, Seller.id == SellerOrder.seller_id)
                .outerjoin(DriverProfile, DriverProfile.id == DeliveryJob.driver_id).where(audience))

    def target(order_id, parcel_id):
        return {"CUSTOMER": f"/orders/{order_id}", "SELLER": f"/seller?tab=orders&incident={parcel_id}",
                "DRIVER": "/driver", "ADMIN": f"/admin?tab=incidents&parcel={parcel_id}"}[user.role]

    events = db.execute(scope(select(DeliveryEvent, SellerOrder.id, SellerOrder.order_id)
        .join(DeliveryJob, DeliveryJob.id == DeliveryEvent.delivery_job_id)
        .join(Delivery, Delivery.id == DeliveryJob.delivery_id)
        .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id))
        .where(DeliveryEvent.event_type.in_(event_types)).order_by(DeliveryEvent.id.desc()).limit(60))
    notices = []
    for event, parcel_id, order_id in events:
        title = event_types[event.event_type]
        if event.event_type == "INCIDENT_REQUEST_REVIEWED":
            title = {"REFERRED": "Đã tiếp nhận yêu cầu", "NEEDS_EVIDENCE": "Yêu cầu cần bổ sung chứng từ",
                     "REJECTED": "Yêu cầu đã bị từ chối", "REFUND_APPROVED": "Admin đã duyệt hồ sơ hoàn tiền"}.get(
                         event.metadata_json.get("decision"), title)
        if event.event_type == "COD_FAILED_ADVANCE_UPDATED":
            title = {"REQUEST": "Đã lập hồ sơ hoàn ứng", "APPROVE": "Admin đã duyệt hồ sơ hoàn ứng",
                     "REJECT": "Hồ sơ hoàn ứng đã bị từ chối",
                     "PAYMENT_REPORT": "Đã nộp chứng từ chi hộ", "RECOVERY_REPORT": "Đã nộp chứng từ thu hồi",
                     "RECOVERY_VERIFY": "Đã xác minh thu hồi khoản chi hộ",
                     "PAYMENT_REJECT": "Chứng từ chi hộ cần đối soát lại",
                     "RECOVERY_REJECT": "Chứng từ thu hồi cần đối soát lại"}.get(event.metadata_json.get("action"), title)
        link = target(order_id, parcel_id)
        if user.role == "ADMIN" and (event.event_type.startswith("COD_") or event.event_type == cod.ADMIN_RETURN_VERIFIED):
            link = "/admin?tab=deliveries"
        notices.append({"id": f"delivery-event-{event.id}", "title": title, "at": event.created_at,
                        "detail": f"Kiện #{parcel_id}", "to": link, "type": "ORDER"})

    refunds = db.execute(scope(select(FinancialCase, SellerOrder.id, SellerOrder.order_id)
        .join(SellerOrder, SellerOrder.id == FinancialCase.parcel_id)
        .join(Delivery, Delivery.seller_order_id == SellerOrder.id)
        .outerjoin(DeliveryJob, DeliveryJob.delivery_id == Delivery.id))
        .where(FinancialCase.kind == "REFUND").order_by(FinancialCase.created_at.desc()).limit(60))
    for case, parcel_id, order_id in refunds:
        link = target(order_id, parcel_id)
        if user.role == "ADMIN":
            link = "/admin?tab=sellerFinance"
        notices.append({"id": f"refund-request-{case.id}", "title": "Đã lập hồ sơ hoàn tiền",
                        "at": case.created_at, "detail": f"Kiện #{parcel_id}", "to": link, "type": "ORDER"})
        if case.reviewed_at:
            title = "Đã xác minh hoàn tiền" if case.status == "APPLIED" else "Hồ sơ hoàn tiền đã bị từ chối"
            notices.append({"id": f"refund-reviewed-{case.id}", "title": title, "at": case.reviewed_at,
                            "detail": f"Kiện #{parcel_id}", "to": link, "type": "ORDER"})
    return sorted(notices, key=lambda notice: notice["at"], reverse=True)[:60]


@router.get("/seller/cod-failed-advance")
def seller_failed_advances(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    if not cod_failed_advance.enabled(db):
        return []
    jobs = db.execute(text("""
        SELECT DISTINCT j.id,d.seller_order_id FROM cod_failed_advance_events e
        JOIN delivery_jobs j ON j.id=e.job_id JOIN deliveries d ON d.id=j.delivery_id
        JOIN seller_orders p ON p.id=d.seller_order_id WHERE p.seller_id=:seller
    """), {"seller": seller.id})
    result = []
    for job_id, parcel_id in jobs:
        state = cod_failed_advance.summary_for_job(db, job_id)
        state.pop("events")
        result.append({**state, "job_id": job_id, "parcel_id": parcel_id})
    return result


@router.get("/admin/cod-collection/reports")
def admin_cod_collection_reports(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    reports = db.scalars(select(DeliveryEvent).where(
        DeliveryEvent.event_type.in_(cod.REPORT_TYPES)
    ).order_by(DeliveryEvent.created_at.desc(), DeliveryEvent.id.desc())).all()
    reviews = db.scalars(select(DeliveryEvent).where(
        DeliveryEvent.event_type == "COD_COLLECTION_REVIEWED"
    )).all()
    review_by_report = {int((event.metadata_json or {}).get("report_event_id", 0)): event for event in reviews}
    from app.services import local_shipping_remittance, local_shipping_vouchers

    local_freight_enabled = finance_reconciliation.can_review(user) and local_shipping_remittance.available(db)
    result = []
    for event in reports:
        metadata = event.metadata_json or {}
        job = db.get(DeliveryJob, event.delivery_job_id)
        delivery = db.get(Delivery, job.delivery_id) if job else None
        seller_order = db.get(SellerOrder, delivery.seller_order_id) if delivery else None
        review = review_by_report.get(event.id)
        review_metadata = (review.metadata_json or {}) if review else {}
        settlement = db.get(SellerSettlement, seller_order.id) if seller_order else None
        payment = seller_order.order.payment if seller_order else None
        eligible = not commercial_cod.guarded() or commercial_cod.order_allowed(db, seller_order.order_id if seller_order else None)
        direct_allowed = bool(
            eligible and commercial_cod.enabled() and finance_reconciliation.can_review(user) and not settlement
            and event.event_type == cod.COLLECTION and review_metadata.get("approved") is True
            and job and job.status == "DELIVERED"
              and payment and payment.status == 'PAID' and seller_order.order.payment_status == 'PAID'
              and payment.paid_at and payment.transaction_code
              and cod.confirmed_collections(db, seller_order.order_id).get(seller_order.id, Decimal(0)) == seller_order.subtotal + delivery.delivery_fee
            and cod.matched_full_advance(job, seller_order.subtotal))
        freight = (local_shipping_remittance.projection(db, job, admin=True)
                   if local_freight_enabled and event.event_type == cod.COLLECTION and job
                   and review_metadata.get("approved") is True else None)
        if freight is not None:
            direct_allowed = (eligible and not settlement and event.id == freight["collection_report_id"]
                              and freight["can_settle"])
        elif direct_allowed and local_shipping_vouchers.snapshot(db, seller_order.id) is not None:
            direct_allowed = False
        result.append({
            "can_direct_settle": direct_allowed,
            **({"local_freight": freight} if freight is not None else {}),
            "shipping_charge": str(delivery.delivery_fee) if delivery else None,
            "direct_settled": bool(settlement and settlement.custody == "DIRECT"),
            "report_id": event.id,
            "business_write_allowed": not commercial_cod.guarded() or commercial_cod.order_allowed(
                db, seller_order.order_id if seller_order else None),
            "kind": cod.report_kind(event),
            "delivery_job_id": event.delivery_job_id,
            "seller_order_id": metadata.get("seller_order_id"),
            "outcome": metadata.get("outcome"),
            "reason_code": metadata.get("reason_code"),
            "amount": metadata.get("amount"),
            "expected_amount": metadata.get("expected_amount") or (
                str(Decimal(seller_order.subtotal or 0) + Decimal(delivery.delivery_fee or 0)) if seller_order and delivery else None),
            "created_at": event.created_at,
            "status": "PENDING" if not review else ("APPROVED" if review_metadata.get("approved") else "REJECTED"),
            "review_reason": review_metadata.get("reason"),
            "reviewed_by": review.actor_user_id if review else None,
            "reviewed_at": review.created_at if review else None,
            "evidence_url": f"/api/v1/admin/cod-collection/reports/{event.id}/evidence",
        })
    return result


@router.get("/admin/cod-collection/reports/{report_id}/evidence")
def admin_cod_collection_evidence(report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    event = db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.id == report_id,
        DeliveryEvent.event_type.in_((*cod.REPORT_TYPES, cod.RETURN_PAID, cod.RETURN_RECEIVED)),
    ))
    return _cod_evidence_response(event)


@router.get("/seller/cod-reports/{report_id}/evidence")
def seller_cod_evidence(report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    event = db.scalar(select(DeliveryEvent).join(Delivery, Delivery.id == DeliveryEvent.delivery_id)
        .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id)
        .where(DeliveryEvent.id == report_id, SellerOrder.seller_id == seller.id,
               DeliveryEvent.event_type.in_((cod.SELLER_RECEIPT, cod.COLLECTION))))
    if event and event.event_type == cod.COLLECTION and cod.report_kind(event) != "LEGACY_COLLECTION":
        event = None
    return _cod_evidence_response(event)


def _cod_evidence_response(event):
    path_value = (event.metadata_json or {}).get("evidence_file_path") if event else None
    if not path_value:
        raise HTTPException(404, "Evidence not found")
    path = Path(path_value).resolve()
    if path.parent != _MEDIA_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Evidence not found")
    return FileResponse(path, media_type=(event.metadata_json or {}).get("evidence_content_type") or "application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.post("/admin/cod-collection/reports/{report_id}/review", dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_review_cod_collection(report_id: int, payload: AdminCODCollectionReviewIn,
                                user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if settings.commercial_live and not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần Financial Admin để duyệt tiền COD")
    commercial_cod.require_resource(db, 'report', report_id)
    _acquire_sqlite_write_lock(db, "Another Admin review is being processed; retry after it finishes")
    db.scalar(select(Order.id).join(SellerOrder, SellerOrder.order_id == Order.id)
              .join(Delivery, Delivery.seller_order_id == SellerOrder.id)
              .join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
              .join(DeliveryEvent, DeliveryEvent.delivery_job_id == DeliveryJob.id)
              .where(DeliveryEvent.id == report_id).with_for_update(of=Order))
    report = db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.id == report_id,
        DeliveryEvent.event_type.in_(cod.REPORT_TYPES),
    ).with_for_update())
    if not report:
        raise HTTPException(404, "COD report not found")
    if finance_approval.requires_distinct(user.id, report.actor_user_id):
        raise HTTPException(400, "Maker không được tự duyệt báo cáo COD của chính mình")
    prior_reviews = db.scalars(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == report.delivery_job_id,
        DeliveryEvent.event_type == "COD_COLLECTION_REVIEWED",
    )).all()
    if any(int((event.metadata_json or {}).get("report_event_id", 0)) == report.id for event in prior_reviews):
        raise HTTPException(409, "This COD report has already been reviewed")
    metadata = report.metadata_json or {}
    job = db.scalar(select(DeliveryJob).options(
        selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order).selectinload(SellerOrder.order).selectinload(Order.payment)
    ).where(DeliveryJob.id == report.delivery_job_id))
    seller_order = job.delivery.seller_order if job and job.delivery else None
    order = seller_order.order if seller_order else None
    payment = order.payment if order else None
    if not seller_order or not payment or payment.method != "COD":
        raise HTTPException(409, "COD payment is unavailable for this report")
    amount = Decimal(str(metadata.get("amount", "0")))
    if not amount.is_finite() or amount < 0:
        raise HTTPException(409, "Cần đối soát số tiền thu của chứng từ")
    finance_approval.enforce_limit(amount)
    commercial_cod.require_order(db, order.id)
    confirms_buyer_cash = payload.approved and report.event_type == cod.COLLECTION and metadata.get("outcome") == "COLLECTED"
    if confirms_buyer_cash:
        if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
            raise HTTPException(409, "Cần đối soát số tiền thu của chứng từ")
        commercial_money.require_whole_for_order(db, order.id, amount)
        if payment.status in {"REFUNDED", "CANCELLED"} or seller_order.status == "CANCELLED":
            raise HTTPException(409, "Đối soát thanh toán đã hủy hoặc hoàn tiền")
        if cod.report_kind(report) == "DRIVER_COLLECTION" and job.status != "DELIVERED":
            raise HTTPException(409, "Chỉ xác nhận tiền khách trả sau khi giao thành công")
        payable = cod.payable_amount(order)
        confirmed = cod.confirmed_collections(db, order.id)
        approved_total = sum(confirmed.values(), Decimal("0"))
        if approved_total + amount > payable:
            raise HTTPException(409, "Approved COD collection would exceed the order total")
        approved_for_seller_order = confirmed.get(seller_order.id, Decimal("0"))
        allocated_amount = Decimal(seller_order.subtotal or 0) + Decimal(seller_order.delivery.delivery_fee or 0)
        if approved_for_seller_order + amount > allocated_amount:
            raise HTTPException(409, "Approved COD collection would exceed this SellerOrder allocation")

    review = DeliveryEvent(
        delivery_id=report.delivery_id,
        delivery_job_id=report.delivery_job_id,
        event_type="COD_COLLECTION_REVIEWED",
        from_status=job.status if job else None,
        to_status=job.status if job else "DELIVERED",
        actor_user_id=user.id,
        metadata_json={"report_event_id": report.id, "approved": payload.approved,
                       "outcome": metadata.get("outcome"), "amount": str(amount) if payload.approved else "0",
                       "previous_report_state": "PENDING",
                       "new_report_state": "APPROVED" if payload.approved else "REJECTED",
                       "reason": payload.reason.strip()},
    )
    db.add(review)
    if confirms_buyer_cash:
        cod.update_payment(order, approved_total + amount, payable)
        if approved_for_seller_order + amount == allocated_amount:
            loyalty_checkout.close_parcel(db, order, seller_order.id, capture=True)
        commercial_loyalty.sync_order_award(db, order)
    db.commit()
    return {"report_id": report.id, "approved": payload.approved,
            "payment_status": payment.status, "message": "review recorded"}


def _failed_return_terms(db, job):
    if not job or job.status != "FAILED" or not job.delivery or not job.delivery.seller_order:
        raise HTTPException(409, "Refund is only available after failed delivery is returned to the shop")
    delivery, seller_order = job.delivery, job.delivery.seller_order
    order, payment = seller_order.order, seller_order.order.payment if seller_order.order else None
    if not order or not payment or payment.method not in {"WALLET", "COD"}:
        raise HTTPException(409, "Only Wallet or COD orders can be refunded through this endpoint")
    if count_job_photos(db, job, "RETURN_TO_SHOP") < 1:
        raise HTTPException(409, "Return-to-shop evidence is required before refund")
    amount = Decimal(seller_order.subtotal or 0) + Decimal(delivery.delivery_fee or 0)
    refund_cap = Decimal(payment.amount)
    if payment.method == "COD":
        confirmed = cod.confirmed_collections(db, order.id)
        collected_for_seller_order = confirmed.get(seller_order.id, Decimal("0"))
        if collected_for_seller_order <= 0:
            raise HTTPException(409, "COD collection for this SellerOrder has not been approved")
        amount = min(amount, collected_for_seller_order)
        refund_cap = min(cod.payable_amount(order), sum(confirmed.values(), Decimal("0")))
        refund_cap -= (finance_reconciliation.external_refunded(db, order.id)
                       + finance_reconciliation.external_pending(db, order.id))
    if payment.status not in {"PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED"}:
        raise HTTPException(409, "This SellerOrder has no confirmed payment to refund")
    return amount, refund_cap


def _admin_refund_preview(db, job):
    if job.status != "FAILED" or not job.delivery or not job.delivery.seller_order:
        return None
    parcel = job.delivery.seller_order
    order = parcel.order
    if order is None:
        return None
    wallet_id = db.scalar(select(Wallet.id).where(Wallet.user_id == order.customer_id))
    if wallet_id is not None:
        existing = db.scalar(select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type == "REFUND",
            WalletTransaction.status == "COMPLETED",
            WalletTransaction.reference_id.in_([f"order:{order.id}:delivery:{job.id}",
                                                f"order:{order.id}:seller-cancel:{parcel.id}"]),
        ))
        if existing:
            return {"eligible": False, "amount": str(existing.amount), "status": "REFUNDED"}
    try:
        amount, cap = _failed_return_terms(db, job)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return {"eligible": False, "amount": None, "status": "INELIGIBLE", "reason": exc.detail}
    refunded = total_refunded(db, wallet_id, order.id) if wallet_id is not None else Decimal("0")
    eligible = 0 < amount <= cap - refunded
    return {"eligible": eligible, "amount": str(amount) if eligible else None,
            "status": "ELIGIBLE" if eligible else "INELIGIBLE"}


@router.post("/admin/delivery-jobs/{job_id}/failed-return/refund", dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_refund_failed_return(job_id: int, payload: AdminFailedReturnRefundIn,
                               user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if settings.financial_reconciliation_enabled and not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền đối soát tài chính")
    # Serialize SellerOrder refunds before reading the aggregate paid/refunded cap.
    # Match cancellation's parent-first lock order. Read payment and parcel state
    # only after the preceding PostgreSQL transaction has released this order.
    _lock_job_order(db, job_id)
    job = db.scalar(select(DeliveryJob).options(
        selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order).selectinload(SellerOrder.order).selectinload(Order.payment)
    ).where(DeliveryJob.id == job_id).with_for_update())
    if job and settings.commercial_live and settings.financial_reconciliation_enabled:
        current = _admin_refund_preview(db, job)
        if current and current["status"] == "REFUNDED":
            return {"amount": current["amount"], "already_refunded": True}
        approved = _incident_refund_approval(db, job.id)
        if not approved:
            raise HTTPException(409, "Cần người thứ hai xác nhận hồ sơ hoàn của kiện này trước khi hoàn")
        if not current or not current["eligible"] or current["amount"] != approved.metadata_json.get("amount"):
            raise HTTPException(409, "Số tiền hoặc điều kiện hoàn đã thay đổi, cần xác nhận lại hồ sơ")
    amount, refund_cap = _failed_return_terms(db, job)
    seller_order = job.delivery.seller_order
    order = seller_order.order
    payment = order.payment

    try:
        transaction, created = refund_seller_order_to_wallet(
            db, user_id=order.customer_id, amount=amount, order_id=order.id,
            seller_order_id=seller_order.id, delivery_job_id=job.id,
            maximum_amount=refund_cap, reason=payload.reason.strip(),
        )
    except HTTPException:
        db.rollback()
        raise
    if created:
        refunded_total = total_refunded(db, transaction.wallet_id, order.id)
        external = finance_reconciliation.external_refunded(db, order.id)
        payment.status = "REFUNDED" if refunded_total + external >= Decimal(payment.amount) else "PARTIALLY_REFUNDED"
        order.payment_status = payment.status
        db.add(DeliveryEvent(
            delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="FAILED_RETURN_REFUNDED",
            from_status="FAILED", to_status="FAILED", actor_user_id=user.id,
            metadata_json={"amount": str(amount), "wallet_transaction_id": transaction.id,
                           "reason": payload.reason.strip(), "seller_order_id": seller_order.id},
        ))
        db.flush()
        commercial_loyalty.sync_order_award(db, order)
        db.commit()
    else:
        db.rollback()
    return {"job_id": job.id, "seller_order_id": seller_order.id,
            "amount": str(transaction.amount), "wallet_transaction_id": transaction.id,
            "payment_status": payment.status, "idempotent_replay": not created}


@router.get("/delivery-photos/{photo_id}/content")
def delivery_photo_content(photo_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    photo = db.scalar(select(DeliveryPhoto).where(DeliveryPhoto.id == photo_id))
    if not photo:
        raise HTTPException(404, "Photo not found")
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == photo.delivery_job_id))
    delivery = db.scalar(select(Delivery).where(Delivery.id == job.delivery_id)) if job else None
    seller_order = db.scalar(select(SellerOrder).where(SellerOrder.id == delivery.seller_order_id)) if delivery else None
    allowed = user.role == "ADMIN"
    if user.role == "DRIVER":
        profile = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id))
        allowed = bool(profile and profile.status != "SUSPENDED" and job
                       and job.driver_id == profile.id and photo.driver_id == profile.id
                       and attempts.current_photo(job, photo))
    elif user.role == "CUSTOMER":
        order = db.scalar(select(Order).where(Order.id == seller_order.order_id)) if seller_order else None
        if order and order.customer_id == user.id and job and _photo_phase(photo, job) == "DELIVERY":
            allowed = bool(job.status == "DELIVERED" and job.picked_up_at and photo.uploaded_at
                           and photo.uploaded_at > job.picked_up_at)
            if not allowed:
                allowed = db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id == job.id,
                                    DeliveryEvent.event_type == receipt_service.HANDOFF,
                                    DeliveryEvent.metadata_json["photo_id"].as_integer() == photo.id).limit(1)) is not None
    elif user.role == "SELLER":
        seller_id = db.scalar(select(Seller.id).where(Seller.user_id == user.id))
        allowed = bool(seller_id and seller_order and seller_order.seller_id == seller_id
                       and _photo_phase(photo, job) != "FAILED_CALL")
    if not allowed:
        raise HTTPException(404, "Photo not found")
    media_root = _MEDIA_DIR.resolve()
    path = Path(photo.file_path).resolve()
    if path.parent != media_root or not path.is_file():
        raise HTTPException(404, "Photo not found")
    return FileResponse(path, media_type=photo.content_type, headers={"X-Content-Type-Options": "nosniff"})


def _record_driver_location(db: Session, profile: DriverProfile, user: User,
                            latitude: Decimal, longitude: Decimal) -> list[DeliveryJob]:
    now = _legacy_utc_now()
    profile.current_lat = latitude
    profile.current_lng = longitude
    profile.location_updated_at = now
    active_jobs = db.scalars(select(DeliveryJob).where(
        DeliveryJob.driver_id == profile.id,
        DeliveryJob.status.in_(ACTIVE_JOB_STATUSES | {"DRIVER_ASSIGNED"}),
    ).with_for_update(skip_locked=True)).all()
    if commercial_cod.guarded():
        active_jobs = [job for job in active_jobs if commercial_cod.order_allowed(
            db, commercial_cod.resource_order(db, 'job', job.id))]
    if settings.commercial_live and not active_jobs:
        return []
    latest = db.scalar(select(DriverLocation).where(DriverLocation.driver_id == profile.id)
                       .order_by(DriverLocation.recorded_at.desc(), DriverLocation.id.desc()).limit(1))
    location_sampled = latest is None or (now - latest.recorded_at).total_seconds() >= 15
    if location_sampled:
        db.add(DriverLocation(driver_id=profile.id, latitude=latitude,
                              longitude=longitude, recorded_at=now))
    if location_sampled:
        for job in active_jobs:
            last_location_event = db.scalar(select(DeliveryEvent.created_at).where(
                DeliveryEvent.delivery_job_id == job.id,
                DeliveryEvent.event_type == "DRIVER_LOCATION_UPDATED",
            ).order_by(DeliveryEvent.created_at.desc(), DeliveryEvent.id.desc()).limit(1))
            if should_record_location_event(last_location_event, now,
                                            settings.location_event_min_interval_seconds):
                db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
                                     event_type="DRIVER_LOCATION_UPDATED", from_status=job.status,
                                     to_status=job.status, actor_user_id=user.id,
                                     metadata_json={"source": "driver_app"}))
    return active_jobs


@router.post("/drivers/status")
def driver_update_status(payload: DriverStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db, lock=True)
    active_jobs = db.scalar(select(func.count(DeliveryJob.id)).where(
        DeliveryJob.driver_id == profile.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES)
    )) or 0
    if payload.status == "OFFLINE" and active_jobs:
        raise HTTPException(409, "Không thể chuyển ngoại tuyến khi còn chuyến đang xử lý.")
    if payload.status == "AVAILABLE" and active_jobs:
        raise HTTPException(409, "Cần xử lý xong chuyến trước khi chuyển sang sẵn sàng.")
    if (payload.current_lat is None) != (payload.current_lng is None):
        raise HTTPException(422, "Cần gửi cả vĩ độ và kinh độ.")
    if settings.commercial_live and payload.status == "OFFLINE" and payload.current_lat is not None:
        raise HTTPException(422, "Không gửi vị trí khi chuyển sang ngoại tuyến.")
    profile.status = payload.status
    active_jobs = []
    if payload.current_lat is not None:
        active_jobs = _record_driver_location(db, profile, user, payload.current_lat, payload.current_lng)
    db.commit()
    for job in active_jobs:
        _publish_delivery_update(job, "delivery.location.updated")
    if profile.status == "AVAILABLE" and not commercial_cod.guarded():
        waiting = db.scalar(select(DeliveryJob).where(
                            DeliveryJob.status == "SEARCHING_DRIVER",
                            ~DeliveryJob.delivery.has(Delivery.provider == "GRABEXPRESS"))
                            .order_by(DeliveryJob.created_at, DeliveryJob.id).with_for_update(skip_locked=True).limit(1))
        if waiting:
            begin_driver_search(db, waiting, user.id, _road_distance_provider())
            db.commit()
            db.refresh(profile)
    return {"status": profile.status, "current_lat": profile.current_lat, "current_lng": profile.current_lng}


@router.post("/drivers/location")
def driver_update_location(payload: DriverLocationIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db, lock=True)
    if settings.commercial_live and profile.status not in {"AVAILABLE", "BUSY"}:
        raise HTTPException(409, "Chỉ gửi vị trí khi sẵn sàng nhận chuyến hoặc đang giao.")
    active_jobs = _record_driver_location(db, profile, user, payload.latitude, payload.longitude)
    db.commit()
    for job in active_jobs:
        _publish_delivery_update(job, "delivery.location.updated")
    return {"latitude": profile.current_lat, "longitude": profile.current_lng,
            "location_updated_at": profile.location_updated_at}


@router.get("/drivers/earnings")
def driver_earnings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = _require_driver(user, db)
    if settings.commercial_live:
        entries = db.execute(
            select(DriverEarning, Payment.method)
            .join(DeliveryJob, DeliveryJob.id == DriverEarning.delivery_job_id)
            .join(Delivery, Delivery.id == DeliveryJob.delivery_id)
            .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id)
            .outerjoin(Payment, Payment.order_id == SellerOrder.order_id)
            .where(DriverEarning.driver_id == profile.id)
            .order_by(DriverEarning.created_at.desc())
        ).all()
        return {"total_earnings": profile.total_earnings, "entries": [
            {"id": earning.id, "delivery_job_id": earning.delivery_job_id, "delivery_fee": earning.delivery_fee,
             "driver_amount": earning.driver_amount, "platform_amount": earning.platform_amount,
             "status": earning.status, "created_at": earning.created_at, "payment_method": method}
            for earning, method in entries
        ]}
    entries = db.scalars(select(DriverEarning).where(DriverEarning.driver_id == profile.id).order_by(DriverEarning.created_at.desc())).all()
    return {"total_earnings": profile.total_earnings, "entries": entries}


@router.get("/admin/drivers")
def admin_list_drivers(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    profiles = db.scalars(select(DriverProfile).order_by(DriverProfile.created_at.desc())).all()
    return [{"id": row.id, "user_id": row.user_id, "full_name": row.full_name, "phone": row.phone,
             "status": row.status, "rating": row.rating, "total_deliveries": row.total_deliveries,
             "total_earnings": row.total_earnings} for row in profiles]


@router.get("/admin/delivery-jobs")
def admin_list_delivery_jobs(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    jobs = db.scalars(select(DeliveryJob).options(
        selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order).selectinload(SellerOrder.order).selectinload(Order.payment),
        selectinload(DeliveryJob.events),
    ).order_by(DeliveryJob.created_at.desc()).limit(500)).all()
    eligible = operations_capabilities.eligible_orders(db, [job.delivery.seller_order.order for job in jobs
                                                            if job.delivery and job.delivery.seller_order])
    output = []
    for job in jobs:
        preview = _admin_refund_preview(db, job)
        if preview and preview["eligible"] and settings.commercial_live and settings.financial_reconciliation_enabled:
            approval = _incident_refund_approval(db, job.id)
            preview["pending_approval"] = not approval or approval.metadata_json.get("amount") != preview["amount"]
        operations = operations_capabilities.for_parcel(job.delivery.seller_order if job.delivery else None, user, eligible)
        if preview and (not operations['business_write_allowed'] or (
                commercial_cod.guarded() and is_payos_delivery(job.delivery))):
            preview['eligible'] = False
        output.append({**_driver_job_payload(job), "failed_return_refund": preview, "operations": operations})
    return output


INCIDENT_REQUESTS = {"REPORT", "CHANGE_DRIVER", "RESCHEDULE", "REDELIVER", "CANCEL_REFUND", "COD_ADVANCE", "DAMAGED"}


def _incident_parcel(parcel_id, user, db, *, lock=False):
    if not settings.commercial_live:
        raise HTTPException(404, "Không tìm thấy kiện")
    if user.role not in {"SELLER", "ADMIN"}:
        raise HTTPException(403, "Bạn không có quyền xử lý kiện này")
    seller = _seller_for_user(user, db) if user.role == "SELLER" else None
    if lock:
        return _locked_parcel(db, parcel_id, seller)
    query = select(SellerOrder).where(SellerOrder.id == parcel_id)
    if seller:
        query = query.where(SellerOrder.seller_id == seller.id)
    parcel = db.scalar(query)
    if not parcel:
        raise HTTPException(404, "Không tìm thấy kiện")
    return parcel


def _incident_events(db, job_id):
    return list(db.scalars(select(DeliveryEvent).where(DeliveryEvent.delivery_job_id == job_id,
        DeliveryEvent.event_type.in_(("INCIDENT_REQUEST", "INCIDENT_REQUEST_REVIEWED", "ADMIN_DRIVER_RELEASED")))
        .order_by(DeliveryEvent.id.desc())).all())


def _incident_refund_approval(db, job_id):
    return next((event for event in _incident_events(db, job_id)
                 if event.event_type == "INCIDENT_REQUEST_REVIEWED"
                 and event.metadata_json.get("decision") == "REFUND_APPROVED"), None)


def _incident_case_views(db, parcel, actor):
    if not finance_reconciliation.enabled():
        return []
    rows = db.scalars(select(FinancialCase).where(FinancialCase.parcel_id == parcel.id,
        FinancialCase.kind == "REFUND",
        or_(FinancialCase.details["cancel_unfulfilled"].as_boolean().is_(True),
            FinancialCase.details["failed_return"].as_boolean().is_(True)))
        .order_by(FinancialCase.created_at.desc())).all()
    staged = set(db.scalars(select(SellerFinanceEvent.subject_id).where(
        SellerFinanceEvent.subject_type == "RECONCILE", SellerFinanceEvent.action == "APPROVED",
        SellerFinanceEvent.subject_id.in_([row.id for row in rows]))))
    def known_money(value):
        # This is a read projection, not a repair or a new refund calculation.
        # Missing/malformed values must never become zero or executable hints.
        if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
            return None
        try:
            amount = Decimal(str(value))
            return amount if amount.is_finite() and amount >= 0 else None
        except (DecimalException, ValueError, TypeError):
            return None

    result = []
    for row in rows:
        details = row.details if isinstance(row.details, dict) else {}
        key = re.fullmatch(r"incident:([1-9][0-9]*)", row.request_key or "")
        request_id = int(key.group(1)) if key else None
        channel = details.get("channel")
        if not isinstance(channel, str) or channel not in {"PAYOS", "WALLET"}:
            channel = None
        goods, freight = (known_money(details.get(name)) for name in ("goods", "freight"))
        amount = None
        if goods is not None and freight is not None:
            try:
                amount = str(goods + freight)
            except DecimalException:
                pass
        payment = parcel.order.payment if parcel.order else None
        # Both prepaid writers require PAYOS/WALLET and the stored payment channel.
        complete = (request_id is not None and channel is not None and amount is not None
                    and payment is not None and channel == payment.method
                    and known_money(details.get("seller_share")) is not None
                    and details.get("funded_by") == "PLATFORM")
        if details.get("failed_return") is True:
            check_id = details.get("return_check_id")
            complete = complete and type(check_id) is int and check_id > 0
        result.append({"id": row.id, "request_id": request_id,
             "status": "APPROVED" if complete and row.status == "PENDING" and row.id in staged else row.status,
             "staged_payos": bool(complete and channel == "PAYOS" and (finance_approval.single_admin() or row.id in staged)),
             "channel": channel, "amount": amount,
             "goods": str(goods) if goods is not None else None,
             "freight": str(freight) if freight is not None else None,
             "failed_return": details.get("failed_return") is True,
             "verification_status": "COMPLETE" if complete else "REVIEW_REQUIRED",
             "read_only_reason": None if complete else "Thông tin đối soát chưa đầy đủ hoặc chưa xác minh; chỉ tra cứu hồ sơ và chứng từ gốc.",
             "maker_id": row.submitted_by, "reviewer_id": row.reviewed_by,
             "evidence_ref": row.evidence_ref if finance_reconciliation.can_review(actor) else None,
             "can_decide": bool(complete and row.status == "PENDING" and not finance_approval.requires_distinct(actor.id, row.submitted_by)
                                and finance_reconciliation.can_review(actor))})
    return result


def _incident_requests(job, audit, refund, proposal, cases, user):
    decisions = {event.metadata_json["request_id"]: event for event in reversed(audit)
                 if event.event_type == "INCIDENT_REQUEST_REVIEWED"}
    accepted = {event.metadata_json.get("request_id") for event in job.events if event.event_type == attempts.SCHEDULE_ACCEPTED}
    case_by_request = {row["request_id"]: row for row in reversed(cases) if row["request_id"] is not None}
    supplements = {event.metadata_json.get("supplement_of"): event.id for event in reversed(audit)
                   if event.event_type == "INCIDENT_REQUEST" and event.metadata_json.get("supplement_of")}
    result = []
    for event in audit:
        if event.event_type != "INCIDENT_REQUEST":
            continue
        review = decisions.get(event.id)
        decision = review.metadata_json["decision"] if review else None
        kind = event.metadata_json["kind"]
        case = case_by_request.get(event.id)
        if decision == "REJECTED" or (case and case["status"] == "REJECTED"):
            state, next_step = "REJECTED", "Xem lý do từ chối trước khi lập yêu cầu mới."
        elif case and case["status"] == "APPLIED":
            state, next_step = "COMPLETED", "Đã đối soát và ghi nhận hoàn tiền."
        elif case and case["status"] == "APPROVED":
            state, next_step = "APPROVED", "Admin ghi nhận chuyển tiền sau khi có chứng từ."
        elif case and case["status"] == "PENDING":
            state, next_step = "WAIT_REVIEW", "Admin đối chiếu số tiền và chứng từ hoàn."
        elif event.id in accepted:
            state = "COMPLETED" if job.status == "DELIVERED" else "EXECUTED"
            next_step = "Xem biên nhận giao." if state == "COMPLETED" else "Điều phối chuyến theo lịch khách đã xác nhận."
        elif proposal and proposal.metadata_json.get("request_id") == event.id:
            state, next_step = "WAIT_CUSTOMER", "Khách xác nhận lịch trong chi tiết đơn."
        elif decision == "REFUND_APPROVED":
            state = "COMPLETED" if refund and refund["status"] == "REFUNDED" else "APPROVED"
            next_step = "Đối chiếu bút toán hoàn." if state == "COMPLETED" else "Người có quyền thực hiện hoàn ví."
        elif event.id in supplements:
            state, next_step = "SUPERSEDED", f"Xem hồ sơ bổ sung #{supplements[event.id]}."
        elif decision == "NEEDS_EVIDENCE":
            state, next_step = "NEEDS_EVIDENCE", "Nhà bán xem yêu cầu chứng từ và gửi hồ sơ bổ sung."
        elif decision == "REFERRED":
            state, next_step = "IN_PROGRESS", "Kiểm chứng chứng từ và chọn hành động phù hợp."
        else:
            state, next_step = "PENDING", "Admin xem xét hồ sơ."
        result.append({"id": event.id, "kind": kind, "reason": event.metadata_json["reason"], "status": state,
                       "next_step": next_step, "created_at": event.created_at, "actor_user_id": event.actor_user_id,
                       "reviewer_id": review.actor_user_id if review else None,
                       "review_reason": review.metadata_json.get("reason") if review else None,
                       "reviewed_at": review.created_at if review else None,
                       "different_reviewer": user.role == "ADMIN" and user.id != event.actor_user_id,
                       "can_review": user.role == "ADMIN" and user.id != event.actor_user_id and state == "PENDING",
                       "can_reject": user.role == "ADMIN" and user.id != event.actor_user_id
                                     and state in {"PENDING", "IN_PROGRESS", "WAIT_CUSTOMER"}})
    return result


@router.get("/delivery-incidents")
def delivery_incident_queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.api.commercial_mis import parcel_sla

    if not settings.commercial_live or user.role not in {"ADMIN", "SELLER"}:
        raise HTTPException(403, "Bạn không có quyền xem hàng đợi")
    query = (select(SellerOrder, Order, Delivery, DeliveryJob).join(Order, Order.id == SellerOrder.order_id)
             .join(Delivery, Delivery.seller_order_id == SellerOrder.id).join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
             .options(selectinload(DeliveryJob.events))
             .order_by(DeliveryJob.updated_at.desc()))
    if user.role == "SELLER":
        query = query.where(SellerOrder.seller_id == _seller_for_user(user, db).id)
    records = db.execute(query).all()
    eligible = operations_capabilities.eligible_orders(db, [order for _, order, _, _ in records])
    results = []
    for parcel, order, delivery, job in records:
        events = [event for event in job.events if event.event_type == "INCIDENT_REQUEST"]
        sla = parcel_sla(delivery, parcel.status, _legacy_utc_now())
        is_failed = job.status in {"FAILED", "RETURN_PENDING"}
        cod_state = cod.job_cod(job)
        stopped = dispatch_cutoff.stopped_event(job)
        if not stopped and not events and not is_failed and sla["sla_status"] != "OVERDUE" and not (cod_state and cod_state["return_due"]):
            continue
        cases = _incident_case_views(db, parcel, user)
        refund = _admin_refund_preview(db, job)
        requests = _incident_requests(job, _incident_events(db, job.id), refund, _schedule_proposal(job), cases, user)
        active = [item for item in requests if item["status"] not in {"COMPLETED", "REJECTED", "SUPERSEDED"}]
        flags = set(item["status"] for item in requests)
        if stopped:
            flags.add(dispatch_cutoff.REASON)
            if parcel.status != "CANCELLED" and stopped.metadata_json.get("outcome") == "REVIEW":
                review_reason = stopped.metadata_json.get("reason")
                flags.add("WAIT_REFUND" if review_reason in {"PAYOS_REFUND", "REFUND_EXISTS"} else "WAIT_REVIEW")
        if sla["sla_status"] == "OVERDUE":
            flags.add("OVERDUE")
        if is_failed:
            flags.add("FAILED")
        if (refund and refund["eligible"]) or any(item["status"] == "PENDING" for item in cases):
            flags.add("WAIT_REFUND")
        if cod_state and cod_state["return_due"]:
            flags.add("COD_ADVANCE")
        flags.update(item["kind"] for item in active)
        results.append({"parcel_id": parcel.id, "order_code": order.order_code or f"#{order.id}",
                        "shop": delivery.shop_name, "job_status": job.status, "parcel_status": parcel.status,
                        "amount_vnd": str(parcel.subtotal + delivery.delivery_fee), "flags": sorted(flags),
                        "pending": bool(active or flags.intersection({"OVERDUE", "WAIT_REFUND", "WAIT_REVIEW", "COD_ADVANCE"})),
                        "request_count": len(active),
                        "created_at": min((event.created_at for event in events if event.created_at), default=None),
                        "due_at": sla.get("sla_end_at"),
                        "request_types": sorted({item["kind"] for item in requests}),
                        "next_step": active[0]["next_step"] if active else None,
                        "operations": operations_capabilities.for_parcel(parcel, user, eligible)})
    return results


@router.get("/delivery-incidents/{parcel_id}")
def delivery_incident(parcel_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.api.commercial_mis import parcel_sla

    parcel = _incident_parcel(parcel_id, user, db)
    delivery = parcel.delivery
    job = delivery.job if delivery else None
    order = parcel.order
    payment = order.payment
    audit = _incident_events(db, job.id) if job else []
    latest_failure = next((event.metadata_json.get("reason_code") for event in reversed(job.events)
                           if event.event_type == "FAILED_DELIVERY_RETURN_STARTED"), None) if job else None
    failed_attempts = sum(event.event_type == "FAILED_DELIVERY_RETURN_STARTED" for event in job.events) if job else 0
    timeouts = sum(event.event_type == "ASSIGNMENT_TIMEOUT" for event in job.events) if job else 0
    refund = _admin_refund_preview(db, job) if job else None
    if refund and refund["eligible"] and settings.financial_reconciliation_enabled:
        approval = _incident_refund_approval(db, job.id)
        refund["pending_approval"] = not approval or approval.metadata_json.get("amount") != refund["amount"]
    proposal = _schedule_proposal(job) if job else None
    cases = _incident_case_views(db, parcel, user)
    inspection = _incident_return_inspection(job) if job else None
    return_evidence = [{"id": photo.id, "url": f"/api/v1/delivery-photos/{photo.id}/content"}
                       for photo in (job.photos if job else ()) if attempts.current_photo(job, photo)
                       and _photo_phase(photo, job) == "RETURN_TO_SHOP"]
    operations = operations_capabilities.for_parcel(parcel, user, operations_capabilities.eligible_orders(db, [order]))
    payload = {
        "order_id": order.id, "order_code": order.order_code, "parcel_id": parcel.id, "parcel_status": parcel.status,
        "job_id": job.id if job else None, "job_status": job.status if job else None,
        "driver": job.driver.full_name if job and job.driver else None,
        "shop": delivery.shop_name if delivery else None,
        "customer": delivery.recipient_name if delivery else None,
        "cod": cod.job_cod(job) if job else None,
        "eta_minutes": job.route_eta_minutes if job and job.status in ACTIVE_JOB_STATUSES else None,
        "reason_code": (dispatch_cutoff.REASON if dispatch_cutoff.stopped_event(job)
                        else latest_failure or ("ASSIGNMENT_TIMEOUT" if timeouts else None)),
        "failed_attempts": failed_attempts, "assignment_timeouts": timeouts,
        "goods_vnd": str(parcel.subtotal), "fee_vnd": str(delivery.delivery_fee) if delivery else None,
        "payment_method": payment.method if payment else None, "payment_status": payment.status if payment else None,
        "refund": refund,
        "cod_advance_due_vnd": (cod.job_cod(job)["return_amount"] if job and cod.job_cod(job)
                               and cod.job_cod(job)["return_due"] else "0"),
        "can_finance_review": finance_reconciliation.can_review(user),
        "can_assign": bool(user.role == "ADMIN" and job and job.status in {"CREATED", "SEARCHING_DRIVER"}
                           and not attempts.pending_cancellation(db, job)
                           and not dispatch_cutoff.dispatch_closed(delivery)
                           and not attempts.express_outside_window(job, _legacy_utc_now())
                           and delivery.provider != "GRABEXPRESS" and delivery.status != ROUTING_REVIEW),
        "can_release": bool(user.role == "ADMIN" and job and job.status in {"DRIVER_ASSIGNED", "DRIVER_ACCEPTED"}
                            and not job.picked_up_at and not cod.open_cash_handoff(job) and delivery.provider != "GRABEXPRESS"),
        "can_cancel_unpaid": (user.role == "ADMIN" and _can_cancel_unpaid_incident(parcel)
                             and not cod.confirmed_collections(db, parcel.order_id).get(parcel.id)),
        "can_schedule": user.role == "ADMIN" and _can_reschedule(parcel),
        "can_prepare_redelivery": user.role == "ADMIN" and bool(return_evidence) and job.status == "FAILED"
                                  and payment is not None and payment.method in {"PAYOS", "WALLET"} and payment.status == "PAID"
                                  and not _incident_refund_approval(db, job.id),
        "can_prepare_prepaid_cancel": finance_reconciliation.enabled() and finance_reconciliation.can_review(user)
                                      and attempts.can_cancel_prepaid(parcel,allow_partial=settings.finance_ui_w04_test_enabled),
        "schedule_proposal": proposal.metadata_json if proposal else None,
        "return_evidence": return_evidence, "prepaid_cases": cases,
        "return_inspection": ({"id": inspection.id, "actor_id": inspection.actor_user_id, "at": inspection.created_at,
                               **inspection.metadata_json} if inspection else None),
        "can_inspect_return": user.role == "SELLER" and job is not None and job.status == "FAILED" and bool(return_evidence),
        "use_explicit_failed_refund": finance_reconciliation.enabled(),
        "can_prepare_failed_refund": bool(finance_reconciliation.enabled() and finance_reconciliation.can_review(user)
                                        and inspection and job.status == "FAILED" and payment
                                        and payment.method in {"WALLET", "PAYOS"} and payment.status in {"PAID", "PARTIALLY_REFUNDED"}),
        "attempt_count": 1 + sum(event.event_type == attempts.RETRY_EVENT for event in job.events) if job else 0,
        "history": [{"id": event.id, "type": event.event_type, "actor_id": event.actor_user_id, "at": event.created_at,
                     "previous": event.metadata_json.get("previous"), "updated": event.metadata_json.get("updated")}
                    for event in reversed(job.events) if event.event_type in {
                        "INCIDENT_SCHEDULE_PROPOSED", attempts.SCHEDULE_ACCEPTED, attempts.RETRY_EVENT,
                        "FAILED_DELIVERY_RETURN_STARTED", "PAYOS_REVIEW_RETURN_STARTED", "FAILED_DELIVERY_RETURNED", "FAILED_RETURN_REFUNDED",
                        "ADMIN_PREPAID_CANCELLED", "ADMIN_INCIDENT_CANCELLED", "ADMIN_DRIVER_RELEASED",
                        "ADMIN_INCIDENT_DRIVER_ASSIGNED", "INCIDENT_RETURN_INSPECTED"}][:30] if job else [],
        "requests": _incident_requests(job, audit, refund, proposal, cases, user) if job else [],
        **parcel_sla(delivery, parcel.status, _legacy_utc_now()),
    }
    masked = operations_capabilities.mask_locked_incident(payload, operations)
    if (user.role == "SELLER" and job and job.status == "FAILED" and return_evidence
            and limited_payos.paid_fulfillment_allowed(db, order.id, review_return=True)):
        masked["can_inspect_return"] = True
    return masked


@router.post("/delivery-incidents/{parcel_id}/request")
def request_delivery_incident(parcel_id: int, kind: Annotated[str, Body()],
                              reason: Annotated[str, Body(min_length=5, max_length=300)],
                              user: User = Depends(current_user), db: Session = Depends(get_db), *,
                              supplement_of: Annotated[int | None, Body()] = None):
    parcel = _incident_parcel(parcel_id, user, db, lock=True)
    job = parcel.delivery.job if parcel.delivery else None
    if (not job or parcel.status == "CANCELLED"
            or (parcel.status == "DELIVERED" and kind not in {"REPORT", "COD_ADVANCE"})):
        raise HTTPException(409, "Kiện đã kết thúc hoặc chưa có chuyến")
    reason = reason.strip()
    if kind not in INCIDENT_REQUESTS or len(reason) < 5:
        raise HTTPException(422, "Chọn loại yêu cầu và nhập lý do ít nhất 5 ký tự")
    audit = _incident_events(db, job.id)
    if supplement_of:
        prior = next((event for event in audit if event.id == supplement_of and event.event_type == "INCIDENT_REQUEST"), None)
        if (not prior or prior.metadata_json["kind"] != kind
                or not any(event.event_type == "INCIDENT_REQUEST_REVIEWED" and
                    event.metadata_json.get("request_id") == supplement_of and
                    event.metadata_json.get("decision") == "NEEDS_EVIDENCE" for event in audit)):
            raise HTTPException(409, "Yêu cầu không chờ bổ sung")
    reviewed = {event.metadata_json["request_id"] for event in audit if event.event_type == "INCIDENT_REQUEST_REVIEWED"}
    pending = next((event for event in audit if event.event_type == "INCIDENT_REQUEST"
                    and event.metadata_json["kind"] == kind and event.id not in reviewed), None)
    if pending:
        return {"id": pending.id, "status": "PENDING", "created": False}
    event = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_REQUEST",
                          actor_user_id=user.id, from_status=job.status, to_status=job.status,
                          metadata_json={"kind": kind, "reason": reason, "supplement_of": supplement_of})
    db.add(event)
    db.flush()
    result = {"id": event.id, "status": "PENDING", "created": True}
    db.commit()
    return result


@router.post("/delivery-incidents/{parcel_id}/requests/{request_id}/review", dependencies=[Depends(finance_approval.confirm_sensitive)])
def review_delivery_incident(parcel_id: int, request_id: int, decision: Annotated[Literal["REFERRED", "NEEDS_EVIDENCE", "REJECTED", "REFUND_APPROVED"], Body()],
                             reason: Annotated[str, Body(min_length=5, max_length=300)],
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin")
    parcel = _incident_parcel(parcel_id, user, db, lock=True)
    job = parcel.delivery.job if parcel.delivery else None
    event = db.get(DeliveryEvent, request_id)
    if not job or not event or event.delivery_job_id != job.id or event.event_type != "INCIDENT_REQUEST":
        raise HTTPException(404, "Không tìm thấy yêu cầu")
    if len(reason.strip()) < 5:
        raise HTTPException(422, "Nhập lý do ít nhất 5 ký tự")
    prior = next((item for item in _incident_events(db, job.id) if item.event_type == "INCIDENT_REQUEST_REVIEWED"
                  and item.metadata_json["request_id"] == request_id
                  and not (decision in {"REFUND_APPROVED", "REJECTED", "NEEDS_EVIDENCE"} and item.metadata_json["decision"] == "REFERRED")), None)
    if prior:
        if prior.metadata_json["decision"] != decision:
            raise HTTPException(409, "Yêu cầu đã được xử lý")
        return {"id": request_id, "status": decision}
    if decision != "REJECTED" and finance_approval.requires_distinct(user.id, event.actor_user_id):
        raise HTTPException(403, "Người xét duyệt phải khác người gửi")
    if any(item.event_type == attempts.SCHEDULE_ACCEPTED and item.metadata_json.get("request_id") == request_id
           for item in job.events):
        raise HTTPException(409, "Lịch đã được khách xác nhận")
    review_amount = None
    if decision == "REFUND_APPROVED":
        if finance_reconciliation.enabled():
            raise HTTPException(409, "Lập hồ sơ hoàn có tiền hàng và phí giao riêng")
        if (event.metadata_json["kind"] != "CANCEL_REFUND" or finance_approval.requires_distinct(user.id, event.actor_user_id)
                or not finance_reconciliation.can_review(user)):
            raise HTTPException(403, "Cần người đối soát tài chính khác người gửi yêu cầu")
        if _schedule_proposal(job):
            raise HTTPException(409, "Cần đóng đề xuất đang chờ khách trước khi duyệt hoàn")
        preview = _admin_refund_preview(db, job)
        if not preview or not preview["eligible"]:
            raise HTTPException(409, "Chưa đủ điều kiện hoàn ví")
        review_amount = preview["amount"]
    db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_REQUEST_REVIEWED",
                         actor_user_id=user.id, from_status=job.status, to_status=job.status,
                         metadata_json={"request_id": request_id, "decision": decision, "reason": reason.strip(), "amount": review_amount}))
    db.commit()
    return {"id": request_id, "status": decision}


def _can_cancel_unpaid_incident(parcel):
    payment = parcel.order.payment
    delivery = parcel.delivery
    return bool(delivery and delivery.job and parcel.status not in {"CANCELLED", "DELIVERED", "FAILED", "EXPIRED"}
                and delivery.provider != "GRABEXPRESS" and not _cancellation_after_pickup(parcel)
                and not cod.open_cash_handoff(delivery.job) and payment and payment.method == "COD"
                and payment.status in {"PENDING", "UNPAID"})


@router.post("/delivery-incidents/{parcel_id}/cancel-unpaid")
def cancel_unpaid_incident(parcel_id: int, payload: AdminFailedReturnRefundIn,
                           user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin")
    parcel = _incident_parcel(parcel_id, user, db, lock=True)
    job = parcel.delivery.job if parcel.delivery else None
    if job:
        db.scalar(select(DeliveryJob).where(DeliveryJob.id == job.id).with_for_update()
                  .execution_options(populate_existing=True))
    if job and parcel.status == "CANCELLED" and any(event.event_type == "ADMIN_INCIDENT_CANCELLED" for event in job.events):
        return {"status": "CANCELLED"}
    if not _can_cancel_unpaid_incident(parcel) or cod.confirmed_collections(db, parcel.order_id).get(parcel.id, Decimal(0)) > 0:
        raise HTTPException(409, "Kiện đã có tiền hoặc đã qua bước lấy hàng, cần dùng hồ sơ đối soát")
    _cancel_parcel(db, parcel.order, parcel, user.id, "ADMIN_INCIDENT_CANCELLED", reason=payload.reason)
    db.commit()
    _publish_delivery_update(job)
    return {"status": "CANCELLED"}


def _incident_return_inspection(job):
    marker = attempts.attempt_marker(job)
    return next((event for event in reversed(job.events) if event.event_type == "INCIDENT_RETURN_INSPECTED"
                 and (marker is None or event.id > marker.id)), None)


@router.post("/delivery-incidents/{parcel_id}/return-inspection")
def inspect_incident_return(parcel_id: int, photo_id: Annotated[int, Body()],
                           condition: Annotated[Literal["GOOD", "DAMAGED", "INCOMPLETE"], Body()],
                           reason: Annotated[str, Body(min_length=5, max_length=300)],
                           user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Nhà bán của kiện xác nhận hàng trả")
    parcel = _incident_parcel(parcel_id, user, db, lock=True)
    job = parcel.delivery.job if parcel.delivery else None
    if not job or job.status != "FAILED":
        raise HTTPException(409, "Chuyến chưa hoàn tất trả hàng")
    photo = next((item for item in job.photos if item.id == photo_id and attempts.current_photo(job, item)), None)
    if not photo or _photo_phase(photo, job) != "RETURN_TO_SHOP":
        raise HTTPException(422, "Chọn chứng từ trả thuộc lần giao này")
    path = Path(photo.file_path).resolve()
    if (path.parent != _MEDIA_DIR.resolve() or not path.is_file()
            or limited_payos.review_return_only.get() and not attempts.photo_bytes_available(photo)):
        raise HTTPException(409, "Không đọc được ảnh trả hàng")
    if len(reason.strip()) < 5:
        raise HTTPException(422, "Nhập ghi chú kiểm hàng")
    if attempts.pending_cancellation(db, job) or finance_reconciliation.active_cases(db, parcel.id, "REFUND"):
        raise HTTPException(409, "Kiện đang có hồ sơ tài chính")
    old = _incident_return_inspection(job)
    if old and old.metadata_json == {"photo_id": photo_id, "condition": condition, "reason": reason.strip()}:
        return {"id": old.id}
    event = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_RETURN_INSPECTED",
                          actor_user_id=user.id, from_status=job.status, to_status=job.status,
                          metadata_json={"photo_id": photo_id, "condition": condition, "reason": reason.strip()})
    db.add(event)
    db.flush()
    result = {"id": event.id}
    db.commit()
    return result


@router.post("/delivery-incidents/{parcel_id}/failed-refund")
def submit_failed_incident_refund(parcel_id: int, request_id: Annotated[int, Body()],
                                  goods: Annotated[Decimal, Body(ge=0, max_digits=14, decimal_places=2)],
                                  freight: Annotated[Decimal, Body(ge=0, max_digits=14, decimal_places=2)],
                                  reason: Annotated[str, Body(min_length=5, max_length=40)],
                                  evidence: Annotated[str, Body(min_length=5, max_length=100)],
                                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live or not finance_reconciliation.enabled() or not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền lập hồ sơ đối soát")
    _acquire_sqlite_write_lock(db, "Kiện đang được đối soát")
    order, parcel = finance_reconciliation.lock_parcel(db, parcel_id)
    job = parcel.delivery.job if parcel.delivery else None
    request = db.get(DeliveryEvent, request_id)
    if (not job or not request or request.delivery_job_id != job.id or request.event_type != "INCIDENT_REQUEST"
            or request.metadata_json["kind"] != "CANCEL_REFUND"):
        raise HTTPException(404, "Không tìm thấy yêu cầu hoàn của kiện")
    if any(event.event_type == "INCIDENT_REQUEST_REVIEWED" and event.metadata_json.get("request_id") == request_id
           and event.metadata_json.get("decision") == "REJECTED" for event in job.events):
        raise HTTPException(409, "Yêu cầu đã bị từ chối")
    inspection = _incident_return_inspection(job)
    if not inspection or not order.payment or _schedule_proposal(job) or _incident_refund_approval(db, job.id):
        raise HTTPException(409, "Cần kiểm hàng và đóng phương án giao lại hoặc hoàn đang xung đột")
    if len(reason.strip()) < 5 or len(evidence.strip()) < 5:
        raise HTTPException(422, "Nhập lý do và mã chứng từ")
    details = {"goods": str(goods.quantize(Decimal(".01"))),
        "freight": str(freight.quantize(Decimal(".01"))), "seller_share": "0", "channel": order.payment.method,
        "funded_by": "PLATFORM", "failed_return": True, "return_check_id": inspection.id}
    local_freight = local_shipping_vouchers.snapshot(db, parcel.id)
    if (local_shipping_vouchers.prepaid(local_freight) and goods == parcel.subtotal and freight == parcel.delivery.delivery_fee):
        from app.services import local_shipping_remittance

        for key, source in ((local_shipping_remittance.PLATFORM_REVERSED, 'platform_funded_vnd'),
                            (local_shipping_remittance.SELLER_REVERSED, 'seller_funded_vnd')):
            if local_freight[source]:
                details[key] = local_freight[source]
    case = finance_reconciliation.submit_case(db, parcel.id, "REFUND", user.id, f"incident:{request_id}",
        reason.strip(), evidence.strip(), details)
    result = {"id": case.id, "status": case.status}
    db.commit()
    return result


@router.post("/delivery-incidents/{parcel_id}/prepaid-cancellation")
def submit_prepaid_cancellation(parcel_id: int, request_id: Annotated[int, Body()],
                                reason: Annotated[str, Body(min_length=5, max_length=40)],
                                evidence: Annotated[str, Body(min_length=5, max_length=100)],
                                user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live or not finance_reconciliation.enabled() or not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền lập hồ sơ đối soát")
    _acquire_sqlite_write_lock(db, "Kiện đang được đối soát")
    _, parcel = finance_reconciliation.lock_parcel(db, parcel_id)
    job = parcel.delivery.job if parcel.delivery else None
    event = db.get(DeliveryEvent, request_id)
    if (not job or not event or event.delivery_job_id != job.id or event.event_type != "INCIDENT_REQUEST"
            or event.metadata_json["kind"] != "CANCEL_REFUND"):
        raise HTTPException(404, "Không tìm thấy yêu cầu hủy của kiện")
    if any(line.event_type == "INCIDENT_REQUEST_REVIEWED" and line.metadata_json.get("request_id") == request_id
           and line.metadata_json.get("decision") == "REJECTED" for line in job.events):
        raise HTTPException(409, "Yêu cầu đã bị từ chối")
    if len(reason.strip()) < 5 or len(evidence.strip()) < 5 or not parcel.order.payment:
        raise HTTPException(422, "Nhập lý do, mã chứng từ và kiểm tra thanh toán")
    case = finance_reconciliation.submit_case(db, parcel.id, "REFUND", user.id, f"incident:{event.id}",
        reason.strip(), evidence.strip(), {"goods": str(parcel.subtotal), "freight": str(parcel.delivery.delivery_fee),
        "seller_share": "0", "channel": parcel.order.payment.method, "funded_by": "PLATFORM", "cancel_unfulfilled": True})
    case_id = case.id
    db.commit()
    return {"id": case_id, "status": case.status}


def _can_reschedule(parcel):
    delivery = parcel.delivery
    job = delivery.job if delivery else None
    return bool(job and job.status in {"CREATED", "SEARCHING_DRIVER"} and not job.driver_id
                and not job.picked_up_at and not cod.open_cash_handoff(job)
                and parcel.status in {"CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP"}
                and delivery.delivery_type in {"STANDARD", "SCHEDULED", "EXPRESS", "FAST"}
                and delivery.provider != "GRABEXPRESS" and delivery.status != ROUTING_REVIEW
                and len(parcel.order.seller_orders) == 1
                and parcel.order.payment and (parcel.order.payment.status == "PAID"
                     or (parcel.order.payment.method == "COD" and parcel.order.payment.status == "PENDING")))


def _schedule_proposal(job):
    proposal = next((event for event in reversed(job.events)
                     if event.event_type == "INCIDENT_SCHEDULE_PROPOSED"), None)
    if proposal and not any(event.event_type == "INCIDENT_SCHEDULE_ACCEPTED"
                           and event.metadata_json.get("proposal_id") == proposal.id for event in job.events) and not any(
            event.event_type == "INCIDENT_REQUEST_REVIEWED" and event.metadata_json.get("decision") == "REJECTED"
            and event.metadata_json.get("request_id") == proposal.metadata_json.get("request_id")
            for event in job.events):
        return proposal
    return None


def _schedule_terms(db, parcel, day, slot, *, retry=False):
    if not retry and not _can_reschedule(parcel):
        raise HTTPException(409, "Chỉ đổi lịch đơn một kiện còn chờ phân công và chưa lấy hàng")
    delivery = parcel.delivery
    try:
        normalized = normalize_slot(slot)
        start, end = delivery_window(day, normalized)
        validate_shop_delivery_hours(parcel.shop.opening_time, parcel.shop.closing_time, normalized)
    except DeliveryValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    if start.replace(tzinfo=None) <= _legacy_utc_now() or (day, normalized) == (delivery.delivery_date, delivery.time_slot):
        raise HTTPException(409, "Chọn khung giờ mới trong tương lai")
    if settings.delivery_calendar_enabled and db.get(ShopDeliveryClosure, (parcel.shop_id, day)):
        raise HTTPException(409, "Cửa hàng nghỉ vào ngày đã chọn")
    if delivery.delivery_type in {"EXPRESS", "FAST"}:
        end = start + DELIVERY_SLA
    return normalized, start, end


@router.post("/delivery-incidents/{parcel_id}/schedule", dependencies=[Depends(finance_approval.confirm_sensitive)])
def propose_incident_schedule(parcel_id: int, day: Annotated[date, Body()], slot: Annotated[str, Body()],
                              reason: Annotated[str, Body(min_length=5, max_length=300)],
                              user: User = Depends(current_user), db: Session = Depends(get_db), *,
                              request_id: Annotated[int | None, Body()] = None,
                              return_photo_id: Annotated[int | None, Body()] = None,
                              reuse_verified: Annotated[bool, Body()] = False):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin")
    parcel = _incident_parcel(parcel_id, user, db, lock=True)
    job = parcel.delivery.job if parcel.delivery else None
    if not job:
        raise HTTPException(409, "Kiện chưa có chuyến")
    db.scalar(select(DeliveryJob).where(DeliveryJob.id == job.id).with_for_update()
              .execution_options(populate_existing=True))
    request = db.get(DeliveryEvent, request_id) if request_id else None
    kind = "RESCHEDULE"
    if request_id:
        if (not request or request.delivery_job_id != job.id or request.event_type != "INCIDENT_REQUEST"
                or request.metadata_json["kind"] not in {"REDELIVER", "RESCHEDULE"}):
            raise HTTPException(404, "Không tìm thấy yêu cầu phù hợp")
        if finance_approval.requires_distinct(user.id, request.actor_user_id):
            raise HTTPException(403, "Cần Admin khác người gửi yêu cầu")
        if any(event.metadata_json.get("request_id") == request_id and
                (event.event_type == "INCIDENT_REQUEST_REVIEWED" and event.metadata_json.get("decision") == "REJECTED"
                 or event.event_type == "INCIDENT_SCHEDULE_ACCEPTED") for event in job.events):
            raise HTTPException(409, "Yêu cầu đã từ chối hoặc thực hiện")
        kind = request.metadata_json["kind"]
    retry = kind == "REDELIVER"
    if retry:
        inspection = _incident_return_inspection(job)
        if inspection and (inspection.metadata_json["condition"] != "GOOD" or inspection.metadata_json["photo_id"] != return_photo_id):
            raise HTTPException(409, "Tình trạng hàng do nhà bán xác nhận không phù hợp để giao lại")
        if not reuse_verified or not return_photo_id:
            raise HTTPException(422, "Xác nhận đủ hàng đạt chất lượng để dùng lại và chọn ảnh trả hàng")
        attempts.check_redelivery(db, parcel, day, return_photo_id)
    elif parcel.delivery.delivery_type in {"EXPRESS", "FAST"}:
        if not request_id:
            raise HTTPException(409, "Cần yêu cầu đổi lịch Express từ người khác")
        if parcel.order.payment and parcel.order.payment.method != "COD":
            attempts.prepaid_balance(db, parcel)
    if _incident_refund_approval(db, job.id) or attempts.pending_cancellation(db, job):
        raise HTTPException(409, "Đang có hồ sơ hoàn tiền")
    normalized, start, end = _schedule_terms(db, parcel, day, slot, retry=retry)
    reason = reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "Nhập lý do ít nhất 5 ký tự")
    current = _schedule_proposal(job)
    if current and all(current.metadata_json.get(key) == value for key, value in
                       {"day": day.isoformat(), "slot": normalized, "request_id": request_id,
                        "return_photo_id": return_photo_id, "reason": reason}.items()):
        return {"id": current.id}
    event = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_SCHEDULE_PROPOSED",
                          actor_user_id=user.id, from_status=job.status, to_status=job.status,
                          metadata_json={"day": day.isoformat(), "slot": normalized, "reason": reason,
                                         "kind": kind, "request_id": request_id, "return_photo_id": return_photo_id,
                                         "start": start.isoformat(), "end": end.isoformat(), "extra_charge_vnd": "0"})
    db.add(event)
    db.flush()
    proposal_id = event.id
    db.commit()
    return {"id": proposal_id}


@router.get("/orders/{order_id}/schedule-proposal")
def customer_schedule_proposal(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER" or not settings.commercial_live:
        raise HTTPException(403, "Cần tài khoản khách hàng thương mại")
    order = get_order(order_id, user, db)
    if len(order.seller_orders) != 1:
        return None
    parcel = order.seller_orders[0]
    job = parcel.delivery.job if parcel.delivery else None
    proposal = _schedule_proposal(job) if job else None
    if not proposal or _incident_refund_approval(db, job.id):
        return None
    retry = proposal.metadata_json.get("kind") == "REDELIVER"
    if (retry and job.status != "FAILED") or (not retry and not _can_reschedule(parcel)):
        return None
    return {"id": proposal.id, **{key: proposal.metadata_json.get(key) for key in
                                  ("day", "slot", "reason", "kind", "start", "end", "extra_charge_vnd")}}


@router.post("/orders/{order_id}/schedule-proposal/{proposal_id}/confirm")
def confirm_incident_schedule(order_id: int, proposal_id: int, user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    if user.role != "CUSTOMER" or not settings.commercial_live:
        raise HTTPException(403, "Cần tài khoản khách hàng thương mại")
    _acquire_sqlite_write_lock(db, "Đơn hàng đang được cập nhật")
    order = db.scalar(select(Order).where(Order.id == order_id, Order.customer_id == user.id).with_for_update())
    if not order or len(order.seller_orders) != 1:
        raise HTTPException(404, "Không tìm thấy đơn")
    delivery = order.seller_orders[0].delivery
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id).with_for_update()) if delivery else None
    if job and any(event.event_type == "INCIDENT_SCHEDULE_ACCEPTED"
                   and event.metadata_json.get("proposal_id") == proposal_id for event in job.events):
        return {"status": "CONFIRMED", "proposal_id": proposal_id}
    proposal = _schedule_proposal(job) if job else None
    if not proposal or proposal.id != proposal_id:
        raise HTTPException(409, "Khung đề xuất đã thay đổi")
    if (attempts.pending_cancellation(db, job) or any(
            event.event_type == "INCIDENT_REQUEST_REVIEWED" and event.metadata_json.get("decision") == "REJECTED"
            and event.metadata_json.get("request_id") == proposal.metadata_json.get("request_id")
            for event in job.events)):
        raise HTTPException(409, "Hồ sơ đang chờ hoàn tiền hoặc đề xuất đã bị từ chối")
    day = date.fromisoformat(proposal.metadata_json["day"])
    parcel = order.seller_orders[0]
    if _incident_refund_approval(db, job.id):
        raise HTTPException(409, "Hồ sơ hoàn tiền đã được xác nhận")
    retry = proposal.metadata_json.get("kind") == "REDELIVER"
    if retry:
        inspection = _incident_return_inspection(job)
        if inspection and (inspection.metadata_json["condition"] != "GOOD"
                           or inspection.metadata_json["photo_id"] != proposal.metadata_json["return_photo_id"]):
            raise HTTPException(409, "Kết quả kiểm hàng đã thay đổi")
        attempts.check_redelivery(db, parcel, day, proposal.metadata_json["return_photo_id"])
    elif delivery.delivery_type in {"EXPRESS", "FAST"} and order.payment and order.payment.method != "COD":
        attempts.prepaid_balance(db, parcel)
    slot, start, end = _schedule_terms(db, parcel, day, proposal.metadata_json["slot"], retry=retry)
    try:
        reserve_delivery_slot_capacity(db, parcel.shop_id, day, slot, delivery_type=delivery.delivery_type)
        if day != delivery.delivery_date:
            for item in sorted(order.items, key=lambda line: (line.variant_id, line.id)):
                allocation = item.inventory_reservation
                if not isinstance(allocation, dict) or allocation.get("released") or allocation.get("source") not in {"VARIANT", "BATCH"}:
                    raise HTTPException(409, "Cần đối soát giữ hàng trước khi đổi ngày")
                for lot in allocation.get("lots", []):
                    batch = db.scalar(select(InventoryBatch).where(InventoryBatch.id == lot["batch_id"]).with_for_update())
                    if not batch or batch.variant_id != item.variant_id or batch.status not in {"ACTIVE", "DEPLETED"} or batch.expires_at < day:
                        raise HTTPException(409, "Lô đã giữ không đáp ứng ngày giao mới")
                old_id = allocation.get("calendar_id")
                new = reserve_variant_capacity(db, item.variant_id, day, item.quantity)
                if old_id is not None:
                    prior = db.scalar(select(AvailabilityCalendar).where(AvailabilityCalendar.id == old_id).with_for_update())
                    if (not prior or prior.variant_id != item.variant_id or prior.available_date != delivery.delivery_date
                            or prior.reserved_quantity < item.quantity):
                        raise HTTPException(409, "Chỗ giữ cũ cần đối soát")
                    prior.reserved_quantity -= item.quantity
                item.inventory_reservation = {**allocation, "calendar_id": new.id if new else None}
    except InventoryReservationError as exc:
        raise HTTPException(409, exc.message) from exc
    old = {"day": str(delivery.delivery_date), "slot": delivery.time_slot,
           "sla_start": delivery.sla_started_at.isoformat() if delivery.sla_started_at else None,
           "sla_end": delivery.sla_deadline_at.isoformat() if delivery.sla_deadline_at else None,
           "sla_breached": bool(delivery.sla_breached or
                                (delivery.sla_deadline_at and _legacy_utc_now() > delivery.sla_deadline_at))}
    if retry:
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=attempts.RETRY_EVENT,
                            actor_user_id=user.id, from_status="FAILED", to_status="SEARCHING_DRIVER",
                            metadata_json={"proposal_id": proposal_id, "previous": old, "previous_driver_id": job.driver_id,
                                           "previous_assigned_at": job.assigned_at.isoformat() if job.assigned_at else None,
                                           "previous_picked_up_at": job.picked_up_at.isoformat() if job.picked_up_at else None,
                                           "return_photo_id": proposal.metadata_json["return_photo_id"]}))
        job.status = "SEARCHING_DRIVER"
        job.driver = None
        job.driver_id = None
        job.assigned_at = job.accepted_at = job.picked_up_at = job.delivered_at = None
        job.route_eta_at = job.route_eta_minutes = job.otp_hash = job.otp_expires_at = None
        job.otp_attempts = 0
        job.rejected_driver_ids = []
        job.updated_at = _legacy_utc_now()
        order.status = parcel.status = "READY"
        delivery.status = "WAITING_FOR_DRIVER"
        delivery.sla_delivered_at = None
        delivery.driver_name = delivery.driver_phone = None
        delivery.sla_breached = False
    old['merchant_preparation_due_at'] = parcel.preparation_due_at.isoformat() if parcel.preparation_due_at else None
    delivery.delivery_date = order.requested_delivery_date = day
    delivery.time_slot = order.requested_time_slot = slot
    from app.services import merchant_sla
    if parcel.operations_policy == merchant_sla.POLICY and parcel.operations_activated_at and delivery.delivery_type in {'STANDARD','SCHEDULED'}:
        parcel.preparation_due_at = start.replace(tzinfo=None) - timedelta(minutes=60)
    delivery.sla_started_at, delivery.sla_deadline_at = start.replace(tzinfo=None), end.replace(tzinfo=None)
    if settings.delivery_calendar_enabled:
        db.merge(DeliveryAppointment(delivery_id=delivery.id, starts_at=start, ends_at=end))
    db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_SCHEDULE_ACCEPTED",
                         actor_user_id=user.id, from_status=job.status, to_status=job.status,
                         metadata_json={"proposal_id": proposal_id, "request_id": proposal.metadata_json.get("request_id"),
                                        "kind": proposal.metadata_json.get("kind", "RESCHEDULE"), "previous": old,
                                        "updated": {"day": str(day), "slot": slot, "sla_start": start.isoformat(),
                                                    "sla_end": end.isoformat(), "merchant_preparation_due_at": parcel.preparation_due_at.isoformat() if parcel.preparation_due_at else None}}))
    db.commit()
    return {"status": "CONFIRMED", "proposal_id": proposal_id}


@router.post("/admin/delivery-jobs/{job_id}/release-driver")
def admin_release_driver(job_id: int, payload: AdminFailedReturnRefundIn,
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN" or not settings.commercial_live:
        raise HTTPException(403, "Cần quyền Admin thương mại")
    job = _get_driver_job(db, job_id, lock=True, lock_order=True)
    if job.status == "SEARCHING_DRIVER" and job.driver_id is None:
        if any(event.event_type == "ADMIN_DRIVER_RELEASED" for event in job.events):
            return _driver_job_payload(job)
    if (job.status not in {"DRIVER_ASSIGNED", "DRIVER_ACCEPTED"} or job.picked_up_at or not job.driver_id
            or job.delivery.provider == "GRABEXPRESS" or cod.open_cash_handoff(job)):
        raise HTTPException(409, "Chỉ đổi tài xế trước khi lấy hàng hoặc ứng tiền")
    driver = db.scalar(select(DriverProfile).where(DriverProfile.id == job.driver_id)
                       .with_for_update().execution_options(populate_existing=True))
    other_active = db.scalar(select(DeliveryJob.id).where(DeliveryJob.driver_id == job.driver_id,
        DeliveryJob.id != job.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES)).limit(1))
    record_transition(db, job, "SEARCHING_DRIVER", user.id, "ADMIN_DRIVER_RELEASED",
                      {"reason": payload.reason, "previous_driver_id": job.driver_id})
    if driver and driver.status == "BUSY" and not other_active:
        driver.status = "AVAILABLE"
    job.rejected_driver_ids = list(dict.fromkeys([*(job.rejected_driver_ids or []), job.driver_id]))
    job.driver = None
    job.driver_id = None
    job.assigned_at = job.accepted_at = job.route_eta_at = job.route_eta_minutes = None
    job.otp_hash = job.otp_expires_at = None
    job.otp_attempts = 0
    job.delivery.status = "WAITING_FOR_DRIVER"
    db.commit()
    _publish_delivery_update(job)
    return _driver_job_payload(job)


@router.post("/admin/delivery-jobs/{job_id}/assign")
def admin_assign_driver(job_id: int, payload: AdminAssignDriverIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    reason = payload.reason.strip() if payload.reason else None
    if reason is not None and len(reason) < 5:
        raise HTTPException(422, "Nhập lý do phân công ít nhất 5 ký tự")
    commercial_cod.require_fulfillment_resource(db, 'job', job_id)
    provider = _road_distance_provider()
    prepared = None
    if isinstance(provider, MotorcycleRouteProvider):
        actor_session = (user.status, user.session_version)
        requested_job = db.get(DeliveryJob, job_id)
        requested_driver = db.get(DriverProfile, payload.driver_id)
        if (requested_job and requested_driver and requested_job.status in {"CREATED", "SEARCHING_DRIVER"}):
            prepared = prepare_live_dispatch(db, requested_job, requested_driver, provider)
            if user.role != "ADMIN":
                raise HTTPException(403, "Admin role required")
            if (user.status, user.session_version) != actor_session:
                raise HTTPException(401, "Admin session changed. Sign in again.")
    if settings.commercial_live:
        _lock_job_order(db, job_id)
    job = db.scalar(
        select(DeliveryJob)
        .options(selectinload(DeliveryJob.driver), selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order))
        .where(DeliveryJob.id == job_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not job:
        raise HTTPException(404, "Delivery job not found")
    if job.delivery and job.delivery.provider == "GRABEXPRESS":
        raise HTTPException(409, "LEGACY_GRAB_RECONCILIATION_REQUIRED")
    if job.delivery and job.delivery.status == ROUTING_REVIEW:
        raise HTTPException(409, "PAYOS_ROUTING_REVIEW_REQUIRED")
    driver = db.scalar(select(DriverProfile).where(DriverProfile.id == payload.driver_id)
                       .with_for_update().execution_options(populate_existing=True))
    if not driver:
        raise HTTPException(404, "Driver not found")
    if dispatch_cutoff.dispatch_closed(job.delivery):
        raise HTTPException(409, "Đã đến hạn dừng phân công kiện giao này.")
    if job.status == "DRIVER_ASSIGNED" and job.driver_id == driver.id:
        return _driver_job_payload(job)
    if job.status not in {"CREATED", "SEARCHING_DRIVER"}:
        raise HTTPException(409, f"Cannot assign a driver while job is {job.status}")
    if job.status == "CREATED":
        try:
            record_transition(db, job, "SEARCHING_DRIVER", user.id, event_type="ADMIN_DISPATCH_STARTED")
        except DriverWorkflowError as exc:
            db.rollback()
            raise HTTPException(exc.status_code, exc.message)
    if not _assign_locked_driver(db, job, driver, user.id, provider, prepared=prepared):
        db.rollback()
        raise HTTPException(409, "Không thể phân công: tài xế, điểm giao nhận hoặc ETA tuyến chưa đáp ứng điều kiện. Kiểm tra trạng thái tài xế và hạn giao của cuốc.")
    if reason:
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="ADMIN_INCIDENT_DRIVER_ASSIGNED",
                             actor_user_id=user.id, from_status="SEARCHING_DRIVER", to_status=job.status,
                             metadata_json={"reason": reason, "driver_id": driver.id}))
    db.commit()
    db.refresh(job)
    _publish_delivery_update(job)
    return _driver_job_payload(job)


@router.post("/admin/delivery-jobs/{job_id}/status")
def admin_update_job_status(job_id: int, payload: AdminJobStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    _lock_job_order(db, job_id)
    job = db.scalar(
        select(DeliveryJob)
        .options(
            selectinload(DeliveryJob.driver),
            selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order).selectinload(SellerOrder.order).selectinload(Order.payment),
            selectinload(DeliveryJob.delivery).selectinload(Delivery.seller_order).selectinload(SellerOrder.order).selectinload(Order.seller_orders),
        )
        .where(DeliveryJob.id == job_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not job:
        raise HTTPException(404, "Delivery job not found")

    if job.driver_id is None and job.delivery and job.delivery.provider == "GRABEXPRESS":
        raise HTTPException(409, "LEGACY_GRAB_RECONCILIATION_REQUIRED")
    if job.delivery and job.delivery.status == ROUTING_REVIEW:
        raise HTTPException(409, "PAYOS_ROUTING_REVIEW_REQUIRED")
    next_status = payload.status.upper()
    now = _legacy_utc_now()
    if next_status in {"DELIVERED", "FAILED", "CANCELLED", "EXPIRED", "DRIVER_ASSIGNED"}:
        raise HTTPException(409, f"{next_status} must use its dedicated workflow; direct Admin status override is disabled")
    if job.status in dispatch_cutoff.WAITING and dispatch_cutoff.dispatch_closed(job.delivery, now):
        raise HTTPException(409, "Đã đến hạn dừng điều phối kiện giao này.")
    if next_status not in TRANSITIONS.get(job.status, set()):
        raise HTTPException(409, f"Invalid delivery transition: {job.status} -> {next_status}")
    if next_status == "PICKED_UP" and (
        job.driver_id is None or ((is_payos_delivery(job.delivery) or settings.road_distance_provider.strip().casefold() == "vietmap")
                                  and not dispatch_pickup_verified(db, job, job.delivery))
    ):
        raise HTTPException(409, "Cần tài xế được phân công và xác minh điểm lấy hàng trước khi lấy hàng")
    if next_status == "PICKED_UP" and _count_current_cycle_pickup_photos(db, job) < MIN_DELIVERY_PHOTOS:
        raise HTTPException(422, f"Cần ít nhất {MIN_DELIVERY_PHOTOS} ảnh pickup hợp lệ trước khi xác nhận lấy hàng.")
    if next_status == "PICKED_UP":
        _require_cod_advance(job)

    try:
        transition = record_transition(db, job, next_status, user.id, event_type="ADMIN_STATUS_UPDATED",
                          metadata={"reason": payload.reason.strip()})
        if next_status == "PICKED_UP":
            job.picked_up_at = now
            inventory_costing_service.record_pickup(db, job.delivery.seller_order, transition)
            record_transition(db, job, "DRIVER_TO_CUSTOMER", user.id,
                              event_type="ADMIN_PICKUP_CONFIRMED", metadata={"reason": payload.reason.strip()})
        if job.delivery:
            if next_status in {"DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "PICKED_UP"}:
                job.delivery.status = "DELIVERING"
                if job.delivery.seller_order:
                    job.delivery.seller_order.status = "DELIVERING"
            elif next_status == "DRIVER_TO_SHOP":
                job.delivery.status = "DRIVER_ASSIGNED"
            elif next_status == "ARRIVED_AT_SHOP":
                job.delivery.status = "ARRIVED_AT_SHOP"
    except DriverWorkflowError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    db.commit()
    db.refresh(job)
    _publish_delivery_update(job)
    return _driver_job_payload(job)


@router.get("/orders/{order_id}/delivery-otp")
def customer_delivery_otp(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Customer role required")
    order = db.scalar(select(Order).where(Order.id == order_id, Order.customer_id == user.id))
    if not order:
        raise HTTPException(404, "Order not found")
    jobs = db.scalars(select(DeliveryJob).join(Delivery).join(SellerOrder).where(SellerOrder.order_id == order.id)).all()
    response = []
    payment_review = limited_payos.paid_fulfillment_allowed(db, order.id, review_return=True)
    for job in jobs:
        code = None
        show_code = (job.status == "ARRIVED_AT_CUSTOMER" if settings.commercial_live
                     else job.status not in {"DELIVERED", "CANCELLED", "FAILED", "EXPIRED"})
        if job.otp_hash and show_code and not payment_review:
            try:
                code = customer_otp(job)
            except DriverWorkflowError:
                code = None
        response.append({"job_id": job.id, "status": job.status, "otp_code": code,
                         "expires_at": job.otp_expires_at})
    return {"development_only": not settings.commercial_live, "jobs": response}

def _voucher_discount(voucher, customer_id, subtotal, shop_ids, db, *, active=None):
    now = _legacy_utc_now()
    if not voucher or not (voucher.is_active if active is None else active):
        raise HTTPException(400, "Voucher không hợp lệ hoặc đã tắt")
    from app.services.marketplace_community import require_follower_eligibility
    require_follower_eligibility(db, voucher, customer_id)
    if voucher.starts_at and now < voucher.starts_at or voucher.ends_at and now >= voucher.ends_at:
        raise HTTPException(400, "Voucher chưa bắt đầu hoặc đã hết hạn")
    global_used, used = commercial_vouchers.effective_usage(db, voucher, customer_id)
    if voucher.usage_limit is not None and global_used >= voucher.usage_limit:
        raise HTTPException(400, "Voucher đã hết lượt sử dụng")
    if used >= voucher.per_customer_limit:
        raise HTTPException(400, "Bạn đã sử dụng voucher quá số lần cho phép")
    if subtotal < voucher.min_subtotal:
        raise HTTPException(400, f"Đơn tối thiểu {voucher.min_subtotal}đ để dùng voucher")
    if voucher.scope == "SHOP" and voucher.shop_id not in shop_ids:
        raise HTTPException(400, "Voucher không áp dụng cho các shop trong giỏ hàng")
    amount = subtotal * voucher.discount_value / Decimal("100") if voucher.discount_type == "PERCENTAGE" else voucher.discount_value
    ceiling = subtotal
    if voucher.max_discount is not None:
        ceiling = min(ceiling, voucher.max_discount)
    if voucher.discount_type == "FIXED":
        ceiling = min(ceiling, voucher.discount_value)
    discount = commercial_money.discount_amount(amount, ceiling, commercial_money.quantum())
    if discount <= 0:
        raise HTTPException(400, "Voucher không tạo khoản giảm giá cho giỏ hàng này")
    return discount

@router.get("/customer/addresses", response_model=list[CustomerAddressOut])
def list_customer_addresses(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể quản lý địa chỉ")
    addresses = db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == user.id).order_by(CustomerAddress.is_default.desc(), CustomerAddress.updated_at.desc(), CustomerAddress.id.desc())).all()
    return [_address_view(db, address) for address in addresses]


def _address_view(db, address):
    value = CustomerAddressOut.model_validate(address)
    if settings.commercial_live:
        value.routing_verified = bool(approval_revision(db, "customer-address", address))
        approval = db.get(RoutingLocationApproval, ("customer-address", address.id))
        value.routing_verification_source = approval.verification_source if approval and value.routing_verified else None
        value.location_review_required = bool(approval and approval.review_required)
    return value


def _same_saved_address(address, data):
    return all(getattr(address, key) == value for key, value in data.items() if key != "is_default")


def _existing_customer_address(db, user, payload, data):
    address = db.scalar(select(CustomerAddress).where(
        CustomerAddress.customer_id == user.id,
        CustomerAddress.recipient_phone == payload.recipient_phone,
        CustomerAddress.address == payload.address,
    ))
    if not address:
        return None
    if not _same_saved_address(address, data):
        raise HTTPException(409, "Địa chỉ và số điện thoại này đã được lưu. Hãy chọn hoặc sửa địa chỉ hiện có.")
    proof_applied = False
    if payload.location_verification_token and not approval_revision(db, "customer-address", address):
        proof_applied = store_provider_approval(db, user, "customer-address", address.id, address,
            payload.location_verification_token, user_confirmed=payload.location_verification_confirmed)
    if payload.is_default and not address.is_default:
        db.query(CustomerAddress).filter(CustomerAddress.customer_id == user.id).update(
            {CustomerAddress.is_default: False})
        address.is_default = True
        db.commit()
    elif proof_applied:
        db.commit()
    return _address_view(db, address)


def _lock_customer_address_book(db, customer_id):
    # A row shared by all writes also serializes first-address creation, where
    # there are no address rows to lock yet. Match checkout's User -> address order.
    db.execute(select(User.id).where(User.id == customer_id).with_for_update()).scalar_one()

@router.post("/customer/addresses", response_model=CustomerAddressOut, status_code=201)
def create_customer_address(payload: CustomerAddressIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể quản lý địa chỉ")
    _lock_customer_address_book(db, user.id)
    data = payload.model_dump(exclude={"location_verification_token", "location_verification_confirmed"})
    existing = _existing_customer_address(db, user, payload, data)
    if existing:
        return existing
    if payload.is_default:
        db.query(CustomerAddress).filter(CustomerAddress.customer_id == user.id).update({CustomerAddress.is_default: False})
    proof = payload.location_verification_token
    address = CustomerAddress(customer_id=user.id, **data)
    try:
        db.add(address)
        db.flush()
        store_provider_approval(db, user, "customer-address", address.id, address, proof,
                                user_confirmed=payload.location_verification_confirmed)
        db.commit()
        db.refresh(address)
        return _address_view(db, address)
    except IntegrityError:
        db.rollback()
        _lock_customer_address_book(db, user.id)
        existing = _existing_customer_address(db, user, payload, data)
        if existing:
            return existing
        raise HTTPException(409, "Địa chỉ đã thay đổi trong lúc lưu. Hãy tải lại danh sách địa chỉ.") from None

@router.put("/customer/addresses/{address_id}", response_model=CustomerAddressOut)
def update_customer_address(address_id: int, payload: CustomerAddressIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể quản lý địa chỉ")
    _lock_customer_address_book(db, user.id)
    address = db.scalar(select(CustomerAddress).where(CustomerAddress.id == address_id, CustomerAddress.customer_id == user.id))
    if not address:
        raise HTTPException(404, "Không tìm thấy địa chỉ")
    if payload.is_default:
        db.query(CustomerAddress).filter(CustomerAddress.customer_id == user.id, CustomerAddress.id != address_id).update({CustomerAddress.is_default: False})
    db.refresh(address, with_for_update=True)
    previous_location = location_fingerprint("customer-address", address)
    data = payload.model_dump(exclude={"location_verification_token", "location_verification_confirmed"})
    for key, value in data.items():
        setattr(address, key, value)
    changed = location_fingerprint("customer-address", address) != previous_location
    if changed:
        revoke_location_approval(db, "customer-address", address.id)
    store_provider_approval(db, user, "customer-address", address.id, address,
                            payload.location_verification_token,
                            user_confirmed=payload.location_verification_confirmed)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Địa chỉ và số điện thoại này đã được lưu. Hãy chọn hoặc sửa địa chỉ hiện có.") from None
    db.refresh(address)
    return _address_view(db, address)

@router.delete("/customer/addresses/{address_id}")
def delete_customer_address(address_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể quản lý địa chỉ")
    _lock_customer_address_book(db, user.id)
    address = db.scalar(select(CustomerAddress).where(
        CustomerAddress.id == address_id, CustomerAddress.customer_id == user.id
    ).with_for_update())
    if not address:
        raise HTTPException(404, "Không tìm thấy địa chỉ")
    revoke_location_approval(db, "customer-address", address.id)
    db.delete(address)
    db.commit()
    return {"message": "deleted"}

@router.post("/seller/product-image")
async def upload_product_image(file: UploadFile = File(...), user: User = Depends(current_user)):
    if user.role != "SELLER":
        raise HTTPException(403, "Chỉ tài khoản SELLER mới có quyền tải ảnh sản phẩm")
    extension = ALLOWED_PRODUCT_IMAGE_TYPES.get(file.content_type or "")
    if not extension:
        raise HTTPException(415, "Chỉ hỗ trợ ảnh JPG, PNG hoặc WEBP")
    content = await file.read(MAX_PRODUCT_IMAGE_BYTES + 1)
    if not content:
        raise HTTPException(400, "Ảnh sản phẩm không được để trống")
    if len(content) > MAX_PRODUCT_IMAGE_BYTES:
        raise HTTPException(413, "Ảnh sản phẩm không được vượt quá 5MB")
    _, extension = _validated_photo(content, file.filename or "", file.content_type or "")
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    if settings.commercial_live:
        image_url = await run_in_threadpool(save_product_image, MEDIA_DIR, user.id, extension, content)
        return {"image_url": image_url}
    filename = f"{uuid4().hex}{extension}"
    target = MEDIA_DIR / filename
    target.write_bytes(content)
    return {"image_url": f"/media/{filename}"}

@router.post("/seller/product-video")
async def upload_product_video(file: UploadFile = File(...), user: User = Depends(current_user)):
    if user.role != "SELLER":
        raise HTTPException(403, "Chỉ tài khoản SELLER mới có quyền tải video sản phẩm")
    extension = ALLOWED_PRODUCT_VIDEO_TYPES.get(file.content_type or "")
    if not extension:
        raise HTTPException(415, "Chỉ hỗ trợ video MP4, WEBM hoặc MOV")
    content = await file.read(MAX_PRODUCT_VIDEO_BYTES + 1)
    if not content:
        raise HTTPException(400, "Video sản phẩm không được để trống")
    if len(content) > MAX_PRODUCT_VIDEO_BYTES:
        raise HTTPException(413, "Video sản phẩm không được vượt quá 30MB")
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{extension}"
    (MEDIA_DIR / filename).write_bytes(content)
    return {"video_url": f"/media/{filename}"}

def _otp_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _issue_email_otp(db: Session, email: str, purpose: str) -> None:
    now = _legacy_utc_now()
    latest = db.scalar(select(EmailOtp).where(
        EmailOtp.email == email, EmailOtp.purpose == purpose
    ).order_by(EmailOtp.created_at.desc(), EmailOtp.id.desc()).limit(1))
    if latest and latest.created_at and (now - latest.created_at).total_seconds() < settings.otp_resend_seconds:
        raise HTTPException(429, "Vui lòng chờ trước khi yêu cầu mã OTP mới.")
    limit_otp_delivery(email)
    code = f"{secrets.randbelow(1000000):06d}"
    if settings.commercial_live and purpose == "RESET_PASSWORD" and latest:
        while secrets.compare_digest(latest.code_hash, _otp_hash(code)):
            code = f"{secrets.randbelow(1000000):06d}"
    otp = EmailOtp(
        email=email,
        purpose=purpose,
        code_hash=_otp_hash(code),
        expires_at=now + timedelta(minutes=settings.otp_expire_minutes),
    )
    db.add(otp)
    db.flush()
    demo_sink = settings.demo_otp_sink_enabled and settings.app_env.casefold() in {"demo", "test"}
    if not demo_sink:
        try:
            send_otp_email(email, code, purpose)
        except EmailDeliveryError as exc:
            db.rollback()
            raise HTTPException(503, str(exc)) from None
    db.commit()
    if demo_sink:
        _demo_otp_sink[(email.casefold(), purpose)] = (code, otp.expires_at)


def _consume_email_otp(db: Session, email: str, purpose: str, code: str) -> None:
    _acquire_sqlite_write_lock(db, "Yêu cầu xác thực khác đang được xử lý.")
    otp = db.scalar(select(EmailOtp).where(
        EmailOtp.email == email, EmailOtp.purpose == purpose,
    ).order_by(EmailOtp.created_at.desc(), EmailOtp.id.desc()).limit(1).with_for_update())
    if not otp or otp.consumed_at is not None or otp.expires_at <= _legacy_utc_now():
        raise HTTPException(400, "Mã OTP không tồn tại hoặc đã hết hạn.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Bạn đã nhập sai OTP quá số lần cho phép.")
    otp.attempts += 1
    if not secrets.compare_digest(otp.code_hash, _otp_hash(code)):
        db.commit()
        raise HTTPException(400, "Mã OTP không chính xác.")
    otp.consumed_at = _legacy_utc_now()


def _require_academic_mailbox(email: str) -> None:
    if settings.academic_demo and not settings.public_registration_enabled and email.rpartition("@")[2].casefold() != settings.academic_signup_domain.strip().casefold():
        raise HTTPException(403, "Chỉ hộp thư thử nghiệm đã được duyệt mới có thể yêu cầu mã OTP.")


@router.post("/auth/register", status_code=202)
def register(payload: RegisterIn, db: Session = Depends(get_db)):
    if settings.commercial_live and not settings.public_registration_enabled:
        raise HTTPException(404, "Registration unavailable")
    limit_identity("register", str(payload.email), 3, 900)
    if settings.public_registration_enabled:
        return onboarding.begin_registration(db, payload)
    if payload.role == "DRIVER" or len(payload.password.encode("utf-8")) > 72:
        raise HTTPException(422, "Dữ liệu đăng ký không hợp lệ.")
    _require_academic_mailbox(str(payload.email))
    match = func.lower(User.email) == str(payload.email).lower() if settings.academic_demo else User.email == payload.email
    if db.scalar(select(User.id).where(match)) is not None:
        raise HTTPException(409, "Email already exists")
    role = payload.role
    if settings.academic_demo and role == "SELLER":
        raise HTTPException(403, "Tài khoản người bán được cấp riêng cho buổi demo.")
    user = User(full_name=payload.full_name, email=payload.email, password_hash=hash_password(payload.password), role=role, status="PENDING_EMAIL")
    db.add(user)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        if getattr(error.orig, 'sqlstate', None) == '23505':
            raise HTTPException(409, "Email already exists") from None
        raise
    if role == "SELLER": db.add(Seller(user_id=user.id, business_name=payload.business_name or payload.full_name))
    db.add(Cart(user_id=user.id)); db.commit()
    _issue_email_otp(db, payload.email, "VERIFY_EMAIL")
    return {"message": "Mã OTP đã được gửi tới email.", "email_verification_required": True}


@router.post("/auth/verify-email")
def verify_email(email: Annotated[EmailStr, Body()], code: Annotated[str, Body(pattern=r"^[0-9]{6}$")],
                 password: Annotated[str | None, Body(max_length=72)] = None, db: Session = Depends(get_db)):
    if settings.commercial_live and not settings.public_registration_enabled:
        raise HTTPException(404, "Registration unavailable")
    limit_identity("verify-email", str(email), 10 if settings.public_registration_enabled else 5, 900)
    if settings.public_registration_enabled:
        return onboarding.verify_registration(db, email, code, password)
    _consume_email_otp(db, str(email), "VERIFY_EMAIL", code)
    user = db.scalar(select(User).where(User.email == str(email)).with_for_update())
    if not user:
        raise HTTPException(400, "Email hoặc mã OTP không hợp lệ.")
    if user.status != "PENDING_EMAIL":
        raise HTTPException(409, "Tài khoản không ở trạng thái chờ xác thực.")
    _demo_otp_sink.pop((str(email).casefold(), "VERIFY_EMAIL"), None)
    user.email_verified_at = _legacy_utc_now()
    user.status = "ACTIVE"
    db.commit()
    return {"message": "Email đã được xác thực."}


@router.post("/auth/demo/otp")
def get_demo_otp(email: Annotated[EmailStr, Body(embed=True)], request: Request):
    """Read the random OTP from the opt-in in-memory local demo mail sink."""
    if not (settings.demo_otp_sink_enabled and settings.app_env.casefold() in {"demo", "test"}):
        raise HTTPException(404, "Không tìm thấy tài nguyên")
    try:
        host = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        raise HTTPException(404, "Không tìm thấy tài nguyên")
    if not host.is_loopback:
        raise HTTPException(404, "Không tìm thấy tài nguyên")
    key = (str(email).casefold(), "VERIFY_EMAIL")
    item = _demo_otp_sink.get(key)
    if not item or item[1] <= _legacy_utc_now():
        _demo_otp_sink.pop(key, None)
        raise HTTPException(404, "Mã OTP demo không tồn tại hoặc đã hết hạn.")
    return {"code": item[0], "expires_at": item[1]}


@router.post("/auth/resend-verification")
def resend_verification(email: Annotated[EmailStr, Body(embed=True)],
                        password: Annotated[str | None, Body(max_length=72)] = None, db: Session = Depends(get_db)):
    if settings.commercial_live and not settings.public_registration_enabled:
        raise HTTPException(404, "Registration unavailable")
    limit_identity("resend-verification", str(email), 3, 900)
    if settings.public_registration_enabled:
        return onboarding.resend_registration(db, email, password)
    _require_academic_mailbox(str(email))
    user = db.scalar(select(User).where(User.email == str(email)))
    if not user or user.email_verified_at:
        return {"message": "Nếu email tồn tại và chưa xác thực, mã OTP sẽ được gửi lại."}
    _issue_email_otp(db, str(email), "VERIFY_EMAIL")
    return {"message": "Mã OTP đã được gửi lại."}


@router.post("/auth/forgot-password")
def forgot_password(email: Annotated[EmailStr, Body(embed=True)], response: Response,
                    db: Session = Depends(get_db)):
    limit_identity("forgot-password", str(email), 3, 900)
    _require_academic_mailbox(str(email))
    if settings.onboarding_available:
        # Resend and verification use the same per-email transaction lock.
        onboarding.lock_email(db, onboarding.canonical(email))
    match = func.lower(User.email) == str(email).lower() if settings.onboarding_available else User.email == str(email)
    user = db.scalar(select(User).where(match))
    if not settings.commercial_live:
        if user and user.status != "LOCKED":
            _issue_email_otp(db, user.email, "RESET_PASSWORD")
        return {"message": "Nếu email tồn tại, mã khôi phục sẽ được gửi tới email."}

    if user and user.status != "LOCKED":
        try:
            _issue_email_otp(db, user.email, "RESET_PASSWORD")
        except HTTPException as exc:
            # Delivery-only throttles and failures are private. Identity and
            # network limits still apply uniformly before this lookup.
            if exc.status_code not in (429, 503):
                raise
            db.rollback()
            if exc.status_code == 503:
                logger.warning("Password recovery OTP delivery unavailable.")

    response.headers["Retry-After"] = str(settings.otp_resend_seconds)
    return {
        "message": "Nếu tài khoản đủ điều kiện, bạn sẽ nhận được mã khôi phục qua email.",
        "resend_after_seconds": settings.otp_resend_seconds,
    }


@router.post("/auth/reset-password")
def reset_password(payload: ResetPasswordIn, db: Session = Depends(get_db)):
    limit_identity("reset-password", str(payload.email), 5, 900)
    if settings.commercial_live:
        policy_error = new_password_error(payload.new_password, payload.confirm_password)
        if policy_error:
            raise HTTPException(422, policy_error)
    elif len(payload.new_password.encode("utf-8")) > 72:
        raise HTTPException(422, "Mật khẩu vượt quá 72 byte.")
    match = func.lower(User.email) == str(payload.email).lower() if settings.onboarding_available else User.email == str(payload.email)
    if settings.onboarding_available:
        onboarding.lock_email(db, onboarding.canonical(payload.email))
    email = db.scalar(select(User.email).where(match))
    _consume_email_otp(db, email or str(payload.email), "RESET_PASSWORD", payload.code)
    user = db.scalar(select(User).where(User.email == email, User.status != "LOCKED").with_for_update())
    if not user:
        raise HTTPException(400, "Email hoặc mã OTP không hợp lệ.")
    user.password_hash = hash_password(payload.new_password)
    user.session_version = uuid4().hex
    db.commit()
    return {"message": "Mật khẩu đã được cập nhật."}

@router.post("/auth/login", response_model=TokenOut)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    limit_identity("login", payload.username, 5, 300)
    user = db.scalar(select(User).where(User.email == payload.username))
    if user is None and settings.onboarding_available:
        user = db.scalar(select(User).where(func.lower(User.email) == payload.username.lower()))
    if not user or not onboarding.password_matches(payload.password, user.password_hash): raise HTTPException(401, "Incorrect email or password")
    if user.status == "LOCKED":
        raise HTTPException(403, "Tài khoản đã bị khóa. Vui lòng liên hệ quản trị viên.")
    if not may_use_session(user):
        raise HTTPException(403, "Vui lòng xác thực email trước khi đăng nhập.")
    if settings.commercial_live:
        version = new_login_version()
        # A single UPDATE serializes simultaneous password and Google logins.
        # Compare the checked credentials and status in case either changed
        # while bcrypt was running. Never sign a version read after commit.
        changed = db.execute(update(User).where(
            User.id == user.id, User.password_hash == user.password_hash,
            User.status == user.status, User.role == user.role,
        ).values(session_version=version).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(401, "Incorrect email or password")
        token = create_token(user, version=version)
        db.commit()
    else:
        token = create_token(user)
    if settings.protected_storefront:
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        set_academic_session(response, token)
        return response
    return TokenOut(access_token=token)

@router.get("/auth/me", response_model=UserOut)
def me(response: Response, user: User = Depends(session_user)):
    if settings.commercial_live:
        response.headers[SESSION_HEADER] = session_marker(user.id, user.session_version)
        response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/auth/logout", status_code=204, response_class=Response)
def logout(user: User = Depends(session_user), db: Session = Depends(get_db),
           token: str = Depends(request_token)):
    _, issued_version = _session_from_token(token)
    allowed = ('ACTIVE', PENDING_REVIEW) if settings.onboarding_available and user.role in {"SELLER", "DRIVER"} else ('ACTIVE',)
    result = db.execute(
        update(User).where(
            User.id == user.id,
            User.status.in_(allowed),
            User.session_version == issued_version,
        ).values(session_version=uuid4().hex)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(401, "Phiên đã hết hiệu lực.")
    db.commit()
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    # A delayed commercial logout response must never delete a newer cookie
    # set by a login in another tab. The signed cookie is already revoked.
    if settings.protected_storefront and not settings.commercial_live:
        response.delete_cookie(ACADEMIC_SESSION, path="/", secure=True, httponly=True, samesite="lax")
    return response

@router.put("/auth/me", response_model=UserOut)
def update_profile(payload: ProfileUpdateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.full_name = payload.full_name.strip()
    if len(user.full_name) < 2:
        raise HTTPException(422, "Họ tên phải có ít nhất 2 ký tự.")
    db.commit()
    db.refresh(user)
    return user

@router.post("/auth/change-password")
def change_password(payload: ChangePasswordIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db), response: Response = None):
    if settings.commercial_live:
        policy_error = new_password_error(payload.new_password, payload.confirm_password)
        if policy_error:
            raise HTTPException(422, policy_error)
    version = user.session_version
    _acquire_sqlite_write_lock(db, "Một yêu cầu đổi mật khẩu đang được xử lý.")
    user = db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))
    if not user or user.status != "ACTIVE" or user.session_version != version:
        raise HTTPException(401, "Phiên đã hết hiệu lực.")
    matches = (onboarding.password_matches if settings.commercial_live else verify_password)
    if not matches(payload.current_password, user.password_hash):
        raise HTTPException(400, "Mật khẩu hiện tại không chính xác.")
    if payload.current_password == payload.new_password:
        raise HTTPException(400, "Mật khẩu mới cần khác mật khẩu hiện tại.")
    user.password_hash = hash_password(payload.new_password)
    user.session_version = uuid4().hex
    token = create_token(user)
    db.commit()
    if settings.protected_storefront:
        set_academic_session(response, token)
        return {"message": "Mật khẩu đã được cập nhật."}
    return {"message": "Mật khẩu đã được cập nhật.", "access_token": token, "token_type": "bearer"}

def _seller_for_user(user: User, db: Session) -> Seller:
    if user.role != "SELLER":
        raise HTTPException(403, "Chỉ tài khoản SELLER mới có quyền này")
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(404, "Hồ sơ seller chưa tồn tại")
    return seller

def _shop_for_seller(shop_id: int, seller: Seller, db: Session) -> Shop:
    shop = db.scalar(select(Shop).where(Shop.id == shop_id, Shop.seller_id == seller.id))
    if not shop:
        raise HTTPException(404, "Không tìm thấy shop thuộc tài khoản của bạn")
    return shop

def _public_product(product: Product, sales=None) -> ProductOut:
    """Return a product without seller location details."""
    result = ProductOut.model_validate(product)
    stocks = {v.id: sellable_stock(v, _business_today()) for v in product.variants}
    product_sales, variant_sales = sales if sales is not None else ({}, {})
    known_sales = settings.commercial_live
    return result.model_copy(update={
        **sales_view(product_sales if known_sales and sales is not None else None, product.id),
        "variants": [v.model_copy(update={"stock_quantity": stocks[v.id], **sales_view(variant_sales if known_sales and sales is not None else None, v.id)}) for v in result.variants],
        "shop_name": product.shop.name if product.shop else None,
        "shop_city": None,
        "shop_district": None,
    })


def _public_catalog_products(db, rows):
    rows = list(rows)
    # Academic deliberately omits Commercial financial/reconciliation tables.
    # Missing evidence there is unknown, not zero, and must not query that schema.
    sales = verified_quantities(db, [row.id for row in rows]) if settings.commercial_live else None
    return [_public_product(row, sales) for row in rows]


def _with_canonical_product_images(product):
    if not settings.commercial_live:
        return product
    cover, gallery, variants = canonical_product_images(
        MEDIA_DIR, settings.frontend_origins, product.image_url, product.image_urls,
        [variant.image_urls for variant in product.variants],
    )
    return product.model_copy(update={"image_url": cover, "image_urls": gallery, "variants": [
        variant.model_copy(update={"image_urls": images}) for variant, images in zip(product.variants, variants)
    ]})

def _seller_shop_query(seller_id: int, shop_id: int | None):
    query = select(Shop).where(Shop.seller_id == seller_id)
    if shop_id is not None:
        query = query.where(Shop.id == shop_id)
    return query.order_by(Shop.id.asc()).limit(1)


@router.get("/seller/shop", response_model=ShopOut)
def seller_shop(user: User = Depends(current_user), db: Session = Depends(get_db),
                shop_id: Annotated[int | None, Query(gt=0)] = None):
    seller = _seller_for_user(user, db)
    shop = db.scalar(_seller_shop_query(seller.id, shop_id))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    if not settings.demo_read_only:
        _ensure_shop_code(shop, db)
        db.commit()
    return ShopOut.model_validate(shop).model_copy(update={
        "delivery_fee": None, "express_fee": None,
        "routing_verified": bool(approval_revision(db, "shop", shop)) if settings.commercial_live else False,
        "routing_verification_source": (db.get(RoutingLocationApproval, ("shop", shop.id)).verification_source
            if settings.commercial_live and approval_revision(db, "shop", shop) else None),
        "location_review_required": bool(settings.commercial_live and
            (approval := db.get(RoutingLocationApproval, ("shop", shop.id))) and approval.review_required),
        **seller_pickup.projection(db, shop),
    })

@router.put("/seller/shop", response_model=ShopOut)
def update_seller_shop(payload: ShopUpsertIn, user: User = Depends(current_user), db: Session = Depends(get_db),
                       shop_id: Annotated[int | None, Query(gt=0)] = None):
    seller = _seller_for_user(user, db)
    if seller_pickup.enabled():
        db.get(Seller, seller.id, with_for_update=True, populate_existing=True)
    shop = db.scalar(_seller_shop_query(seller.id, shop_id).with_for_update())
    if not shop:
        if shop_id is not None:
            raise HTTPException(404, "Shop chưa được tạo")
        shop = Shop(seller_id=seller.id, name=payload.name, status="ACTIVE"); db.add(shop)
        db.flush()
        _ensure_shop_code(shop, db)
        _ensure_shop_delivery_slots(db, shop)
    if settings.commercial_live:
        opening = payload.opening_time if "opening_time" in payload.model_fields_set else shop.opening_time
        closing = payload.closing_time if "closing_time" in payload.model_fields_set else shop.closing_time
        if {"opening_time", "closing_time"} & payload.model_fields_set and (
            bool(opening) != bool(closing) or opening and (
                any(not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) for value in (opening, closing))
                or opening >= closing
            )
        ):
            raise HTTPException(422, "Nhập giờ mở cửa và đóng cửa hợp lệ trong cùng ngày.")
        latitude = payload.latitude if "latitude" in payload.model_fields_set else shop.latitude
        longitude = payload.longitude if "longitude" in payload.model_fields_set else shop.longitude
        if {"latitude", "longitude"} & payload.model_fields_set and (latitude is None) != (longitude is None):
            raise HTTPException(422, "Ghim cửa hàng cần đủ kinh độ và vĩ độ.")
    # Only overwrite the keys the client actually sent — partial updates
    # (e.g. saving just the storefront decoration) must never wipe other fields.
    previous_location = location_fingerprint("shop", shop)
    data = payload.model_dump(exclude={"location_verification_token", "location_verification_confirmed", "pickup_address_confirmed"},
                              exclude_unset=True)
    proof = payload.location_verification_token
    pickup_confirmation = seller_pickup.prepare_update(db, shop, data, payload.pickup_address_confirmed) if seller_pickup.enabled() else None
    for field, value in data.items():
        # JSON columns must receive plain data, not pydantic instances.
        if field == "promo_banners":
            value = [b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else b for b in (value or [])]
        setattr(shop, field, value)
    if settings.commercial_live and "featured_product_ids" in payload.model_fields_set:
        featured = set(payload.featured_product_ids)
        owned = set(db.scalars(select(Product.id).where(Product.shop_id == shop.id, Product.id.in_(featured))))
        if len(featured) != len(payload.featured_product_ids) or featured != owned:
            raise HTTPException(422, "Sản phẩm nổi bật phải thuộc cửa hàng và không được trùng.")
    if {"latitude", "longitude"} & payload.model_fields_set:
        shop.location_updated_at = _legacy_utc_now() if shop.latitude is not None and shop.longitude is not None else None
    if seller_pickup.enabled():
        if pickup_confirmation:
            db.flush()
            seller_pickup.store_confirmation(db, user, shop, pickup_confirmation)
    else:
        if location_fingerprint("shop", shop) != previous_location:
            revoke_location_approval(db, "shop", shop.id)
        store_provider_approval(db, user, "shop", shop.id, shop, proof,
                                user_confirmed=payload.location_verification_confirmed)
    if (settings.commercial_live and "delivery_radius_km" in payload.model_fields_set and shop.delivery_radius_km
            and not db.scalar(select(DeliveryZone.id).where(DeliveryZone.shop_id == shop.id).limit(1))):
        db.add(DeliveryZone(shop_id=shop.id, zone_name="Vùng giao của cửa hàng",
                            radius_km=shop.delivery_radius_km, pricing_modifier=1, is_active=True))
    db.commit(); db.refresh(shop)
    return ShopOut.model_validate(shop).model_copy(update={
        "delivery_fee": None, "express_fee": None,
        "routing_verified": bool(approval_revision(db, "shop", shop)) if settings.commercial_live else False,
        "routing_verification_source": (db.get(RoutingLocationApproval, ("shop", shop.id)).verification_source
            if settings.commercial_live and approval_revision(db, "shop", shop) else None),
        "location_review_required": bool(settings.commercial_live and
            (approval := db.get(RoutingLocationApproval, ("shop", shop.id))) and approval.review_required),
        **seller_pickup.projection(db, shop),
    })

@router.get("/seller/shop/delivery-slots")
def seller_delivery_slots(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    rows = db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id).order_by(DeliverySlot.time_slot)).all()
    return {"shop_id": shop.id, "slots": rows}

@router.get("/seller/shop/delivery-zones", response_model=list[DeliveryZoneOut])
def seller_delivery_zones(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    zones = db.scalars(select(DeliveryZone).where(DeliveryZone.shop_id == shop.id).order_by(DeliveryZone.radius_km.asc())).all()
    return zones

@router.post("/seller/shop/delivery-zones", response_model=DeliveryZoneOut, status_code=201)
def create_seller_delivery_zone(payload: DeliveryZoneIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    existing = db.scalar(select(DeliveryZone).where(DeliveryZone.shop_id == shop.id, func.lower(DeliveryZone.zone_name) == payload.zone_name.strip().lower()))
    if existing:
        raise HTTPException(409, f"Khu vực '{payload.zone_name}' đã tồn tại cho shop này")
    zone = DeliveryZone(
        shop_id=shop.id,
        zone_name=payload.zone_name.strip(),
        radius_km=payload.radius_km,
        is_active=payload.is_active,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone

@router.put("/seller/shop/delivery-zones/{zone_id}", response_model=DeliveryZoneOut)
def update_seller_delivery_zone(zone_id: int, payload: DeliveryZoneUpdateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    zone = db.scalar(select(DeliveryZone).where(DeliveryZone.id == zone_id, DeliveryZone.shop_id == shop.id))
    if not zone:
        raise HTTPException(404, "Khu vực giao hàng không tồn tại")
    if payload.zone_name is not None:
        name = payload.zone_name.strip()
        dup = db.scalar(select(DeliveryZone).where(DeliveryZone.shop_id == shop.id, func.lower(DeliveryZone.zone_name) == name.lower(), DeliveryZone.id != zone_id))
        if dup:
            raise HTTPException(409, f"Khu vực '{name}' đã tồn tại cho shop này")
        zone.zone_name = name
    if payload.radius_km is not None:
        zone.radius_km = payload.radius_km
    if payload.is_active is not None:
        zone.is_active = payload.is_active
    db.commit()
    db.refresh(zone)
    return zone

@router.delete("/seller/shop/delivery-zones/{zone_id}", status_code=204)
def delete_seller_delivery_zone(zone_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    zone = db.scalar(select(DeliveryZone).where(DeliveryZone.id == zone_id, DeliveryZone.shop_id == shop.id))
    if not zone:
        raise HTTPException(404, "Khu vực giao hàng không tồn tại")
    db.delete(zone)
    db.commit()
    return Response(status_code=204)

@router.get("/shops/{shop_id}/delivery-zones", response_model=list[DeliveryZoneOut])
def get_shop_delivery_zones(shop_id: int, db: Session = Depends(get_db)):
    shop = db.get(Shop, shop_id)
    if not shop:
        raise HTTPException(404, "Shop không tồn tại")
    zones = db.scalars(select(DeliveryZone).where(DeliveryZone.shop_id == shop_id, DeliveryZone.is_active == True).order_by(DeliveryZone.radius_km.asc())).all()
    return zones

@router.put("/seller/shop/delivery-slots")
def update_seller_delivery_slots(payload: DeliverySlotsConfigIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(404, "Shop chưa được tạo")
    existing = {row.time_slot: row for row in db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id)).all()}
    requested = {item.time_slot: item for item in payload.slots}
    for time_slot, row in existing.items():
        if time_slot not in requested:
            row.is_active = False
    for time_slot, item in requested.items():
        row = existing.get(time_slot)
        if row:
            row.is_active = item.is_active
            row.capacity = item.capacity
        else:
            db.add(DeliverySlot(shop_id=shop.id, time_slot=time_slot, is_active=item.is_active, capacity=item.capacity))
    db.commit()
    rows = db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id).order_by(DeliverySlot.time_slot)).all()
    return {"shop_id": shop.id, "slots": rows}

@router.get("/seller/shops/{shop_id}/delivery-closures")
def seller_delivery_closures(shop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    if not settings.delivery_calendar_enabled:
        raise HTTPException(503, "Lịch nghỉ giao hàng chưa khả dụng")
    shop = db.scalar(select(Shop.id).where(Shop.id == shop_id, Shop.seller_id == seller.id))
    if shop is None:
        raise HTTPException(404, "Không tìm thấy shop")
    return list(db.scalars(select(ShopDeliveryClosure.date).where(
        ShopDeliveryClosure.shop_id == shop_id, ShopDeliveryClosure.date >= _business_today()
    ).order_by(ShopDeliveryClosure.date)))


@router.put("/seller/shops/{shop_id}/delivery-closures/{day}")
def update_delivery_closure(shop_id: int, day: date, closed: Annotated[bool, Body(embed=True)],
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    if not settings.delivery_calendar_enabled:
        raise HTTPException(503, "Lịch nghỉ giao hàng chưa khả dụng")
    if day < _business_today():
        raise HTTPException(422, "Ngày nghỉ đã qua")
    _acquire_sqlite_write_lock(db, "Lịch đang được cập nhật, vui lòng thử lại")
    shop = db.scalar(select(Shop.id).where(Shop.id == shop_id, Shop.seller_id == seller.id).with_for_update())
    if shop is None:
        raise HTTPException(404, "Không tìm thấy shop")
    closure = db.get(ShopDeliveryClosure, (shop_id, day))
    if closed and not closure:
        booked = db.scalar(select(Delivery.id).where(
            Delivery.shop_id == shop_id, Delivery.delivery_date == day,
            Delivery.status.not_in(("CANCELLED", "FAILED", "DELIVERED")),
        ).limit(1))
        if booked is not None:
            raise HTTPException(409, "Ngày này đã có đơn đang giao hoặc đã đặt lịch")
        db.add(ShopDeliveryClosure(shop_id=shop_id, date=day))
    elif not closed and closure:
        db.delete(closure)
    db.commit()
    return {"shop_id": shop_id, "date": day, "closed": closed}


@router.get("/seller/variants/{variant_id}/shipping-profile")
def get_variant_shipping_profile(variant_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    if settings.parcel_pricing is None:
        raise HTTPException(503, "Cấu hình đóng gói chưa khả dụng")
    shop = db.scalar(select(Shop.id).join(Product).join(ProductVariant)
                     .where(ProductVariant.id == variant_id, Shop.seller_id == seller.id))
    if shop is None:
        raise HTTPException(404, "Không tìm thấy biến thể")
    profile = db.get(VariantShippingProfile, variant_id)
    return serialize_shipping_profile(profile) if profile else None


def serialize_shipping_profile(profile):
    names = ("variant_id", "mass_g", "length_mm", "width_mm", "height_mm")
    return {name: getattr(profile, name) for name in names}


@router.put("/seller/variants/{variant_id}/shipping-profile")
def update_variant_shipping_profile(
    variant_id: int, mass_g: Annotated[int, Body(gt=0, le=100000)],
    length_mm: Annotated[int, Body(gt=0, le=5000)], width_mm: Annotated[int, Body(gt=0, le=5000)],
    height_mm: Annotated[int, Body(gt=0, le=5000)], user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    seller = _seller_for_user(user, db)
    if settings.parcel_pricing is None:
        raise HTTPException(503, "Cấu hình đóng gói chưa khả dụng")
    _acquire_sqlite_write_lock(db, "Thông tin kiện hàng đang được cập nhật")
    shop = db.scalar(select(Shop.id).join(Product).join(ProductVariant)
                     .where(ProductVariant.id == variant_id, Shop.seller_id == seller.id).with_for_update(of=Shop))
    if shop is None:
        raise HTTPException(404, "Không tìm thấy biến thể")
    profile = db.get(VariantShippingProfile, variant_id)
    if not profile:
        profile = VariantShippingProfile(variant_id=variant_id)
        db.add(profile)
    profile.mass_g, profile.length_mm, profile.width_mm, profile.height_mm = mass_g, length_mm, width_mm, height_mm
    db.commit()
    return serialize_shipping_profile(profile)


@router.get("/seller/categories", response_model=list[CategoryOut])
def seller_categories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _seller_for_user(user, db)
    return db.scalars(select(Category).order_by(Category.name, Category.id)).all()


@router.get("/seller/products", response_model=list[SellerProductOut])
def seller_products(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    stmt = select(Product).options(
        selectinload(Product.variants).selectinload(ProductVariant.inventory_batches),
        selectinload(Product.options), selectinload(Product.shop),
    ).join(Shop).where(Shop.seller_id == seller.id).order_by(Product.id.desc())
    rows = db.scalars(stmt).all()
    reserved_by_variant = {}
    if settings.commercial_live:
        variant_ids = [variant.id for product in rows for variant in product.variants]
        if variant_ids:
            for variant_id, allocation in db.execute(select(OrderItem.variant_id, OrderItem.inventory_reservation)
                .join(SellerOrder, and_(SellerOrder.order_id == OrderItem.order_id, SellerOrder.shop_id == OrderItem.shop_id))
                .join(Delivery, Delivery.seller_order_id == SellerOrder.id, isouter=True)
                .join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id, isouter=True)
                .where(OrderItem.variant_id.in_(variant_ids), SellerOrder.seller_id == seller.id,
                       SellerOrder.status.not_in(("DELIVERED", "CANCELLED")),
                       DeliveryJob.picked_up_at.is_(None))):
                if not isinstance(allocation, dict) or type(allocation.get("stock_quantity")) is not int:
                    reserved_by_variant[variant_id] = None
                elif not allocation.get("released") and reserved_by_variant.get(variant_id, 0) is not None:
                    reserved_by_variant[variant_id] = reserved_by_variant.get(variant_id, 0) + allocation.get("stock_quantity", 0)
    costing_variants = set()
    if settings.commercial_live:
        from app.api.inventory_costing import _enabled
        if _enabled(db):
            costing_variants = set(db.scalars(text("""
                SELECT DISTINCT b.variant_id FROM inventory_batches b
                JOIN inventory_lot_details d ON d.batch_id=b.id
                JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
                JOIN shops s ON s.id=p.shop_id WHERE s.seller_id=:seller
            """), {"seller": seller.id}))
    today = _business_today()
    results = []
    for product in rows:
        result = ProductOut.model_validate(product)
        stock_by_id = {variant.id: sellable_stock(variant, today) for variant in product.variants}
        data = result.model_dump()
        batch_variant_ids = {variant.id for variant in product.variants if variant.inventory_batches}
        for variant in data["variants"]:
            variant["sellable_stock_quantity"] = stock_by_id[variant["id"]]
            variant["has_batches"] = variant["id"] in batch_variant_ids
            variant["costing_managed"] = variant["id"] in costing_variants
            variant["reserved_stock_quantity"] = reserved_by_variant.get(variant["id"], 0) if settings.commercial_live else None
        data.update(shop_name=product.shop.name, shop_city=product.shop.city, shop_district=product.shop.district)
        results.append(SellerProductOut.model_validate(data))
    return results

@router.get("/seller/variants/{variant_id}/batches", response_model=list[InventoryBatchOut])
def seller_variant_batches(variant_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    variant = db.scalar(select(ProductVariant).join(Product).join(Shop).where(ProductVariant.id == variant_id, Shop.seller_id == seller.id))
    if not variant:
        raise HTTPException(404, "Không tìm thấy biến thể thuộc shop của bạn")
    return db.scalars(select(InventoryBatch).where(InventoryBatch.variant_id == variant_id).order_by(InventoryBatch.expires_at, InventoryBatch.id)).all()

@router.post("/seller/variants/{variant_id}/batches", response_model=InventoryBatchOut, status_code=201)
def create_inventory_batch(variant_id: int, payload: InventoryBatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    variant = db.scalar(select(ProductVariant).join(Product).join(Shop).where(ProductVariant.id == variant_id, Shop.seller_id == seller.id).with_for_update(of=ProductVariant))
    if not variant:
        raise HTTPException(404, "Không tìm thấy biến thể thuộc shop của bạn")
    if settings.commercial_live:
        from app.api.inventory_costing import _enabled

        if _enabled(db) and db.scalar(text("""SELECT b.id FROM inventory_batches b
            JOIN inventory_lot_details d ON d.batch_id=b.id WHERE b.variant_id=:variant LIMIT 1"""),
            {"variant":variant_id}):
            raise HTTPException(409, "SKU đã dùng phiếu nhập có giá vốn")
    if settings.commercial_live:
        require_batch_transition(db, variant)
        if payload.received_at:
            received = payload.received_at
            if received.tzinfo is None:
                received = received.replace(tzinfo=timezone.utc)
            if received > datetime.now(timezone.utc) or business_date(received) > payload.expires_at:
                raise HTTPException(422, "Ngày nhập không hợp lệ so với ngày hiện tại hoặc hạn dùng.")
    from app.services.inventory_service import validate_sale_date
    try: validate_sale_date(variant,payload.sale_date,payload.expires_at,today=_business_today())
    except InventoryReservationError as exc: raise HTTPException(422,exc.message) from exc
    if payload.expires_at < (_business_today() if settings.commercial_live else date.today()):
        raise HTTPException(400, "Lô hàng đã hết hạn")
    if db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant_id, InventoryBatch.batch_code == payload.batch_code)):
        raise HTTPException(409, "Mã lô đã tồn tại cho biến thể này")
    received_at = payload.received_at or _legacy_utc_now()
    if received_at.tzinfo is not None:
        received_at = received_at.astimezone(timezone.utc).replace(tzinfo=None)
    batch = InventoryBatch(variant_id=variant_id, sale_date=payload.sale_date, batch_code=payload.batch_code, received_at=received_at, expires_at=payload.expires_at, quantity=payload.quantity, available_quantity=payload.quantity)
    db.add(batch); db.commit(); db.refresh(batch)
    return batch

@router.post("/seller/batches/{batch_id}/waste", response_model=InventoryBatchOut)
def waste_inventory_batch(batch_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    batch = db.scalar(select(InventoryBatch).join(ProductVariant).join(Product).join(Shop).where(
        InventoryBatch.id == batch_id, Shop.seller_id == seller.id))
    if batch:
        db.get(ProductVariant, batch.variant_id, with_for_update=True, populate_existing=True)
        batch = db.get(InventoryBatch, batch.id, with_for_update=True, populate_existing=True)
    if not batch:
        raise HTTPException(404, "Không tìm thấy lô hàng thuộc shop của bạn")
    if settings.commercial_live:
        from app.api.inventory_costing import _enabled

        if _enabled(db) and db.scalar(text("SELECT batch_id FROM inventory_lot_details WHERE batch_id=:batch"), {"batch":batch.id}):
            raise HTTPException(409, "Ghi chứng từ hao hụt trong kho giá vốn")
    if batch.wasted_quantity + batch.available_quantity > CART_INTEGER_MAX:
        raise HTTPException(409, "Tổng hao hụt vượt giới hạn lưu trữ của lô.")
    batch.wasted_quantity += batch.available_quantity
    batch.available_quantity = 0
    batch.status = "WASTED"
    db.commit(); db.refresh(batch)
    return batch

def _sync_product_embedding(db: Session, product_id: int) -> None:
    """Keep product_embeddings synced on product mutations without failing catalog writes."""
    provider = configured_embedding_provider()
    if not provider:
        return
    product = db.scalar(
        select(Product)
        .options(
            selectinload(Product.shop), selectinload(Product.category),
            selectinload(Product.variants), selectinload(Product.options),
        )
        .where(Product.id == product_id)
    )
    document = None
    if product and product.status == "ACTIVE" and product.shop and product.shop.status == "ACTIVE":
        if settings.academic_demo:
            document = academic_gemini.controlled_document(product)
        elif settings.commercial_live:
            document = academic_gemini.controlled_commercial_document(product)
        else:
            document = product_embedding_document(product)
    try:
        with db.begin_nested():
            if not document:
                db.execute(
                    text("DELETE FROM product_embeddings WHERE product_id=:pid AND embedding_model=:model AND embedding_version=:version"),
                    {"pid": product_id, "model": provider.model_name, "version": provider.version},
                )
            else:
                upsert_product_embedding(db, product_id, document, provider)
        db.commit()
    except (EmbeddingProviderError, SQLAlchemyError) as exc:
        logger.warning("Product embedding sync skipped for product %s (%s)", product_id, type(exc).__name__)


def _commit_catalog(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Không thể lưu danh mục. Kiểm tra SKU trùng và dữ liệu liên quan.") from None


def _validate_product_edit(db, payload, variants, options, product=None):
    if payload.base_price != getattr(product, "base_price", None) and payload.base_price.as_tuple().exponent < 0:
        raise HTTPException(422, "Giá bán mới phải là số nguyên VND.")
    for rows, existing, label in ((payload.variants, variants, "biến thể"), (payload.options, options, "phụ kiện")):
        for row in rows:
            if row.price != getattr(existing.get(row.id), "price", None) and row.price.as_tuple().exponent < 0:
                raise HTTPException(422, f"Giá {label} mới phải là số nguyên VND.")
    if not settings.commercial_live:
        return
    if payload.category_id is not None and not db.get(Category, payload.category_id):
        raise HTTPException(422, "Danh mục đã chọn không tồn tại.")
    material = payload.material_type if 'material_type' in payload.model_fields_set else getattr(product,'material_type',None)
    for row in payload.variants:
        if row.availability_type == 'SAME_DAY':
            if material != 'FRESH' or row.minimum_preorder_days or row.preparation_time_days or row.stock_quantity:
                raise HTTPException(422,'Hoa trong ngày cần chất liệu hoa tươi, tồn trực tiếp 0 và không có lead time.')
            prior=variants.get(row.id)
            if prior and prior.availability_type!='SAME_DAY' and (prior.stock_quantity or db.scalar(select(InventoryBatch.id).where(InventoryBatch.variant_id==prior.id,InventoryBatch.sale_date.is_(None)).limit(1))):
                raise HTTPException(409,'Tạo SKU riêng hoặc xử lý tồn/lô chưa có ngày bán trước khi đổi sang hoa trong ngày.')
    if product and material!=product.material_type and any(has_open_variant_orders(db,v.id) for v in variants.values()):
        raise HTTPException(409,'Không thể đổi chất liệu khi sản phẩm còn đơn đang xử lý.')
    max_days = (date.max - _business_today()).days - 8
    if any(max(row.minimum_preorder_days, row.preparation_time_days) > max_days for row in payload.variants):
        raise HTTPException(422, "Số ngày chuẩn bị vượt phạm vi của lịch giao.")
    sku_codes = [row.sku for row in payload.variants if row.sku]
    if len(sku_codes) != len(set(sku_codes)):
        raise HTTPException(422, "SKU bị trùng trong sản phẩm.")
    for rows, existing, label in ((payload.variants, variants, "biến thể"), (payload.options, options, "phụ kiện")):
        ids = [row.id for row in rows if row.id is not None]
        if len(ids) != len(set(ids)) or any(row_id not in existing for row_id in ids):
            raise HTTPException(422, f"Danh sách {label} có mã không hợp lệ hoặc bị trùng.")
    if set(options) - {row.id for row in payload.options}:
        raise HTTPException(422, "Phụ kiện đã lưu chưa hỗ trợ ngừng bán. Hãy giữ lại trong biểu mẫu.")


@router.put("/seller/variants/{variant_id}/direct-stock")
def adjust_direct_stock(variant_id: int, payload: DirectStockIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    if not settings.commercial_live:
        raise HTTPException(404, "Không tìm thấy chức năng.")
    variant = db.scalar(select(ProductVariant).join(Product).join(Shop).where(
        ProductVariant.id == variant_id, Shop.seller_id == seller.id,
    ).with_for_update(of=ProductVariant).execution_options(populate_existing=True))
    if variant is None:
        raise HTTPException(404, "Không tìm thấy biến thể thuộc shop của bạn.")
    if db.scalar(select(InventoryBatch.id).where(InventoryBatch.variant_id == variant.id).limit(1)):
        raise HTTPException(409, "SKU theo lô. Hãy điều chỉnh từ lô hàng.")
    if variant.stock_quantity != payload.expected_quantity:
        raise HTTPException(409, "Tồn trực tiếp vừa thay đổi. Hãy tải lại và kiểm kê trước khi lưu.")
    if variant.availability_type=='SAME_DAY': raise HTTPException(409,'Hoa trong ngày chỉ nhập tồn bằng lô có ngày bán.')
    if payload.quantity != variant.stock_quantity and has_open_variant_orders(db, variant.id):
        raise HTTPException(409, "SKU còn đơn đang xử lý. Chờ xử lý xong trước khi điều chỉnh tồn trực tiếp.")
    variant.stock_quantity = payload.quantity
    db.commit()
    return {"stock_quantity": payload.quantity}


@router.post("/seller/products", response_model=ProductOut, status_code=201)
def create_seller_product(payload: ProductCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    if not shop:
        raise HTTPException(400, "Hãy thiết lập thông tin shop trước khi thêm sản phẩm")
    _validate_product_edit(db, payload, {}, {})
    payload = _with_canonical_product_images(payload)
    product = Product(shop_id=shop.id, material_type=payload.material_type, category_id=payload.category_id, name=payload.name, description=payload.description, image_url=payload.image_url, image_urls=payload.image_urls, video_urls=payload.video_urls, flower_type=payload.flower_type, color=payload.color, occasion=payload.occasion, base_price=payload.base_price)
    db.add(product); db.flush()
    for v in payload.variants:
        db.add(ProductVariant(product_id=product.id, **v.model_dump(exclude={"id"})))
    for o in payload.options:
        db.add(ProductOption(product_id=product.id, **o.model_dump(exclude={"id"})))
    _commit_catalog(db)
    _sync_product_embedding(db, product.id)
    obj = db.scalar(select(Product).options(selectinload(Product.variants), selectinload(Product.options), selectinload(Product.shop)).where(Product.id == product.id))
    return ProductOut.model_validate(obj).model_copy(update={"shop_name": obj.shop.name if obj.shop else None, "shop_city": obj.shop.city if obj.shop else None, "shop_district": obj.shop.district if obj.shop else None})

@router.put("/seller/products/{product_id}", response_model=ProductOut)
def update_seller_product(product_id: int, payload: ProductUpdateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    product = db.scalar(select(Product).options(selectinload(Product.options)).join(Shop)
                        .where(Product.id == product_id, Shop.seller_id == seller.id)
                        .with_for_update(of=Product, key_share=True))
    if not product:
        raise HTTPException(404, "Không tìm thấy sản phẩm")
    payload = _with_canonical_product_images(payload)
    locked = db.scalars(select(ProductVariant).where(ProductVariant.product_id == product.id)
                        .order_by(ProductVariant.id).with_for_update().execution_options(populate_existing=True)).all()
    existing_variants = {variant.id: variant for variant in locked}
    existing_options = {option.id: option for option in product.options}
    _validate_product_edit(db, payload, existing_variants, existing_options, product)
    if settings.commercial_live:
        for row in payload.variants:
            variant = existing_variants.get(row.id)
            if variant and (row.availability_type != variant.availability_type or "shipping_method" in row.model_fields_set and row.shipping_method!=variant.shipping_method) and has_open_variant_orders(db, variant.id):
                raise HTTPException(409, "Không thể đổi loại hàng khi biến thể còn đơn đang xử lý.")
    if 'material_type' in payload.model_fields_set: product.material_type=payload.material_type
    product.name=payload.name; product.description=payload.description; product.image_url=payload.image_url; product.image_urls=payload.image_urls; product.video_urls=payload.video_urls; product.flower_type=payload.flower_type; product.color=payload.color; product.occasion=payload.occasion; product.base_price=payload.base_price; product.category_id=payload.category_id; product.status=payload.status
    incoming_variant_ids = set()
    for row in payload.variants:
        data = row.model_dump(exclude={"id"})
        variant = existing_variants.get(row.id)
        if variant is not None and "shipping_method" not in row.model_fields_set:data.pop("shipping_method",None)
        if variant is None:
            db.add(ProductVariant(product_id=product.id, **data))
            continue
        if settings.commercial_live:
            data.pop("stock_quantity")
        for field, value in data.items():
            setattr(variant, field, value)
        variant.is_active = True
        incoming_variant_ids.add(variant.id)
    for variant in locked:
        if variant.id not in incoming_variant_ids:
            variant.is_active = False

    for row in payload.options:
        data = row.model_dump(exclude={"id"})
        option = existing_options.get(row.id)
        if option is None:
            db.add(ProductOption(product_id=product.id, **data))
        else:
            for field, value in data.items():
                setattr(option, field, value)
    _commit_catalog(db)
    _sync_product_embedding(db, product.id)
    obj = db.scalar(select(Product).options(selectinload(Product.variants), selectinload(Product.options), selectinload(Product.shop)).where(Product.id == product.id))
    return ProductOut.model_validate(obj).model_copy(update={"shop_name": obj.shop.name if obj.shop else None, "shop_city": obj.shop.city if obj.shop else None, "shop_district": obj.shop.district if obj.shop else None})

@router.delete("/seller/products/{product_id}")
def delete_seller_product(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = _seller_for_user(user, db)
    product = db.scalar(select(Product).join(Shop).where(Product.id == product_id, Shop.seller_id == seller.id))
    if not product: raise HTTPException(404, "Không tìm thấy sản phẩm")
    product.status = "INACTIVE"
    db.commit()
    _sync_product_embedding(db, product.id)
    return {"message":"Đã ẩn sản phẩm"}

@router.get("/shops")
def shops(city: str|None = None, q: str|None = None, db: Session = Depends(get_db)):
    """List marketplace shops, optionally filtered by city/province or name.

    City is intentionally free-text so the marketplace can support any
    Vietnamese city/province without hard-coding a fixed dropdown.
    """
    stmt = select(Shop).where(Shop.status == "ACTIVE")
    if city:
        city_norm = _norm_text(city)
        shops_rows = db.scalars(stmt.order_by(Shop.id)).all()
        rows = [x for x in shops_rows if city_norm in _norm_text(x.city or "") or city_norm in _norm_text(x.address or "")]
    else:
        rows = db.scalars(stmt.order_by(Shop.id)).all()
    if q:
        qn = _norm_text(q)
        rows = [x for x in rows if qn in _norm_text(x.name or "") or qn in _norm_text(x.description or "") or qn in _norm_text(x.address or "")]
    # Privacy: public listings expose only the coarse district/city area —
    # never the shop's street-level `address`.
    return [{
        "id": x.id, "seller_id": x.seller_id, "name": x.name, "description": x.description,
        "rating": x.rating, "status": x.status,
        "city": x.city, "district": x.district,
    } for x in rows]

@router.get("/shops/{shop_id}")
def shop_detail(
    shop_id: int, db: Session = Depends(get_db),
    page: Annotated[int, Query(ge=1, le=5000)] = 1,
):
    """Public storefront payload: shop profile (incl. decoration fields) plus
    its active products. Works for guests; the seller uses it to preview the
    exact page customers see."""
    shop = db.scalar(select(Shop).where(Shop.id == shop_id, Shop.status == "ACTIVE"))
    if not shop:
        raise HTTPException(404, "Không tìm thấy shop")
    scope = select(Product).where(Product.shop_id == shop.id, Product.status == "ACTIVE")
    query = scope.options(*_catalog_relations())
    featured = []
    if settings.commercial_live:
        featured_ids = (shop.featured_product_ids or [])[:10]
        if featured_ids:
            featured = list(db.scalars(query.where(Product.id.in_(featured_ids))))
            scope = scope.where(Product.id.not_in(featured_ids))
        page_ids = scope.with_only_columns(Product.id).order_by(Product.id.desc()).offset((page - 1) * 24).limit(25)
        ids = list(db.scalars(page_ids))
        has_more = len(ids) > 24
        products = list(db.scalars(
            query.where(Product.id.in_(ids[:24])).order_by(Product.id.desc())
        ))
    else:
        products = list(db.scalars(query.order_by(Product.id.desc())))
        has_more = False
    cards = _public_catalog_products(db, [*featured, *products])
    featured, products = cards[:len(featured)], cards[len(featured):]
    return {"shop": {
        "id": shop.id, "seller_id": shop.seller_id, "name": shop.name,
        "description": shop.description, "rating": shop.rating, "status": shop.status,
        "image_url": shop.image_url, "image_urls": shop.image_urls or [],
        "tagline": shop.tagline, "announcement": shop.announcement,
        "hero_image_url": shop.hero_image_url,
        "featured_product_ids": shop.featured_product_ids or [],
        "promo_banners": shop.promo_banners or [],
        "opening_time": shop.opening_time, "closing_time": shop.closing_time,
        "delivery_fee": None,
        # Privacy: storefront visitors see only the approximate service area
        # (district/city). The street-level `address` stays owner/admin only.
        "city": shop.city, "district": shop.district,
        "service_area": shop.service_area,
        "delivery_radius_km": shop.delivery_radius_km,
    }, "products": products, **({"featured_products": featured, "has_more": has_more} if settings.commercial_live else {})}

def products(q: Annotated[str | None, Query(max_length=200)] = None, shop_id: int|None = None, city: str|None = None, db: Session = Depends(get_db)):
    query = select(Product).join(Shop).where(Product.status == "ACTIVE", Shop.status == "ACTIVE")
    if shop_id:
        query = query.where(Product.shop_id == shop_id)
    if city:
        query = query.where(Shop.city.ilike(f"%{city}%"))
    terms = parse_catalog_query(q)[0]
    if terms:
        # Match the same Unicode search text, but avoid hydrating every product
        # and its relations for a selective search. No unaccent extension needed.
        search_fields = query.with_only_columns(
            Product.id, Product.name, Product.description, Product.flower_type,
            Product.color, Product.occasion, Shop.name,
        ).execution_options(yield_per=500)
        matches = []
        for product_id, *fields in db.execute(search_fields):
            if catalog_matches(terms, fields, flower=fields[2], color=fields[3]):
                matches.append(product_id)
        if not matches:
            return []
        query = query.where(Product.id.in_(matches))
    query = query.options(selectinload(Product.variants).selectinload(ProductVariant.inventory_batches),
                          selectinload(Product.options), selectinload(Product.shop))
    rows = db.scalars(query.order_by(Product.id.desc())).all()
    return _public_catalog_products(db, rows)



def _catalog_relations():
    return (
        selectinload(Product.variants).selectinload(ProductVariant.inventory_batches),
        selectinload(Product.options), selectinload(Product.shop),
    )


def _catalog_price(minimum=None, maximum=None):
    # Mirror sellable_stock and the storefront purchase limit without loading
    # variants or lots into Python. Only join this projection for price filters.
    lots = select(
        InventoryBatch.variant_id,
        func.sum(case(
            (and_(InventoryBatch.status == "ACTIVE", InventoryBatch.expires_at >= _business_today(),
                   or_(InventoryBatch.sale_date.is_(None),InventoryBatch.sale_date == _business_today())),
             InventoryBatch.available_quantity),
            else_=0,
        )).label("available"),
        func.sum(case((and_(InventoryBatch.status=='ACTIVE',InventoryBatch.expires_at>=_business_today(),
                           InventoryBatch.sale_date==_business_today()),InventoryBatch.available_quantity),else_=0)).label('dated_available'),
    ).group_by(InventoryBatch.variant_id).subquery()
    stock = case((ProductVariant.availability_type=='SAME_DAY',func.coalesce(lots.c.dated_available,0)),
                 else_=func.coalesce(lots.c.available, ProductVariant.stock_quantity))
    return select(
        ProductVariant.product_id,
        func.min(ProductVariant.price).label("minimum"),
    ).outerjoin(lots, lots.c.variant_id == ProductVariant.id).where(
        ProductVariant.is_active.is_(True), ProductVariant.price > 0, ProductVariant.price < 10**15,
        ProductVariant.price >= minimum if minimum is not None else true(),
        ProductVariant.price <= maximum if maximum is not None else true(),
        or_(ProductVariant.availability_type.in_(("PRE_ORDER", "MADE_TO_ORDER")),
            and_(ProductVariant.availability_type.in_(("IN_STOCK","SAME_DAY")), stock > 0)),
    ).group_by(ProductVariant.product_id).subquery()


@router.get("/catalog/suggestions")
def public_catalog_suggestions(
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=12)] = 8,
    db: Session = Depends(get_db),
):
    if not q.strip():
        return {"query": "", "items": []}
    _, minimum, maximum = parse_catalog_query(q)
    scope = select(Product.id, Product.name, Product.description, Product.flower_type,
                   Product.occasion, Product.color, Shop.id, Shop.name).join(Shop).where(
        Product.status == "ACTIVE", Shop.status == "ACTIVE",
    )
    # An autocomplete item is a purchase suggestion, not an arbitrary active
    # catalogue row. Rank and budget cannot resurrect unsellable variants.
    prices = _catalog_price(minimum, maximum)
    scope = scope.join(prices, prices.c.product_id == Product.id)
    cursor = db.execute(scope.execution_options(yield_per=500))
    try:
        return catalog_suggestions(cursor, q, limit)
    finally:
        cursor.close()


@router.get("/products", response_model=list[ProductOut])
def public_products(
    response: Response, q: Annotated[str | None, Query(max_length=200)] = None,
    shop_id: int | None = None, city: str | None = None,
    page: Annotated[int, Query(ge=1, le=5000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 24,
    category: Annotated[str | None, Query(max_length=100)] = None,
    min_vnd: Annotated[int | None, Query(ge=0, le=10**15 - 1)] = None,
    max_vnd: Annotated[int | None, Query(ge=0, le=10**15 - 1)] = None,
    min_rating: Annotated[Decimal | None, Query(ge=1, le=5)] = None,
    sort: Literal["relevance", "priceAsc", "priceDesc", "rating", "best_selling"] = "relevance",
    recommended: Annotated[list[int] | None, Query(max_length=12)] = None,
    db: Session = Depends(get_db),
):
    terms, query_min, query_max = parse_catalog_query(q)
    if query_min is not None:
        min_vnd = max(min_vnd or 0, query_min)
    if query_max is not None:
        max_vnd = min(max_vnd, query_max) if max_vnd is not None else query_max
    scope = select(Product).join(Shop).where(Product.status == "ACTIVE", Shop.status == "ACTIVE")
    if shop_id:
        scope = scope.where(Product.shop_id == shop_id)
    if city:
        scope = scope.where(Shop.city.ilike(f"%{city}%"))
    if sort in {"priceAsc", "priceDesc"} or min_vnd is not None or max_vnd is not None:
        prices = _catalog_price(min_vnd, max_vnd)
        scope = scope.outerjoin(prices, prices.c.product_id == Product.id)
        if max_vnd is not None:
            scope = scope.where(prices.c.minimum <= max_vnd)
        if min_vnd is not None:
            scope = scope.where(prices.c.minimum >= min_vnd)
    rating = case((and_(Product.review_count > 0, Product.rating.between(1, 5)), Product.rating))
    if min_rating is not None:
        scope = scope.where(rating >= min_rating)

    rank = {pid: index for index, pid in enumerate(dict.fromkeys(recommended or []))}
    if sort in {"priceAsc", "priceDesc"}:
        price_order = prices.c.minimum.asc() if sort == "priceAsc" else prices.c.minimum.desc()
        scope = scope.order_by(price_order.nulls_last())
    if sort == "rating":
        scope = scope.order_by(rating.desc().nulls_last())
    if sort == "best_selling":
        sales = verified_units_query(db).subquery()
        scope = scope.outerjoin(sales, sales.c.product_id == Product.id).order_by(func.coalesce(sales.c.sold_quantity, 0).desc())
    if sort == "relevance" and rank:
        scope = scope.order_by(case(rank, value=Product.id, else_=len(rank)))
    scope = scope.order_by(Product.id.desc())

    occasion = _norm_text(category or "")
    skip = (page - 1) * page_size
    if terms or occasion:
        projection = scope.with_only_columns(
            Product.id, Product.occasion, Product.name, Product.description, Product.flower_type,
            Product.color, Shop.name,
        ).execution_options(yield_per=500)
        cursor = db.execute(projection)
        ids = []
        scored = []
        use_relevance = sort == "relevance" and terms and not rank
        wanted = skip + page_size + 1
        try:
            for pid, tag, *fields in cursor:
                if occasion and occasion not in _norm_text(tag or "Khác"):
                    continue
                if not catalog_matches(terms, (*fields, tag or "Khác"), flower=fields[2], color=fields[3]):
                    continue
                if use_relevance:
                    import heapq
                    candidate = (catalog_relevance(terms, fields[0], (*fields[1:], tag), flower=fields[2], color=fields[3]), pid)
                    if len(scored) < wanted:
                        heapq.heappush(scored, candidate)
                    elif candidate > scored[0]:
                        heapq.heapreplace(scored, candidate)
                    continue
                if skip:
                    skip -= 1
                    continue
                ids.append(pid)
                if len(ids) > page_size:
                    break
        finally:
            cursor.close()
        if use_relevance:
            ids = [pid for _, pid in sorted(scored, reverse=True)][skip:skip + page_size + 1]
    else:
        ids = list(db.scalars(scope.with_only_columns(Product.id).offset(skip).limit(page_size + 1)))
    response.headers["X-Catalog-Has-More"] = str(len(ids) > page_size).lower()
    page_ids = ids[:page_size]
    if not page_ids:
        return []
    rows = db.scalars(select(Product).join(Shop).options(*_catalog_relations()).where(
        Product.id.in_(page_ids), Product.status == "ACTIVE", Shop.status == "ACTIVE",
    ))
    hydrated = {row.id: row for row in _public_catalog_products(db, rows)}
    return [hydrated[pid] for pid in page_ids if pid in hydrated]


def _require_customer_role(user: User) -> None:
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Customer role required")


@router.get("/wishlist")
def get_wishlist(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    rows = db.scalars(
        select(Wishlist.product_id)
        .join(Product, Wishlist.product_id == Product.id)
        .join(Shop, Product.shop_id == Shop.id)
        .where(Wishlist.user_id == user.id, Product.status == "ACTIVE", Shop.status == "ACTIVE")
        .order_by(Wishlist.created_at.desc())
    ).all()
    return {"product_ids": rows}

@router.post("/wishlist/{product_id}", status_code=201)
def add_wishlist(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    product = db.scalar(select(Product).join(Shop).where(Product.id == product_id, Product.status == "ACTIVE", Shop.status == "ACTIVE"))
    if not product:
        raise HTTPException(404, "Product not found")
    existing = db.scalar(select(Wishlist).where(Wishlist.user_id == user.id, Wishlist.product_id == product_id))
    if not existing:
        db.add(Wishlist(user_id=user.id, product_id=product_id))
        db.commit()
    return {"product_id": product_id, "saved": True}

@router.delete("/wishlist/{product_id}")
def remove_wishlist(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    item = db.scalar(select(Wishlist).where(Wishlist.user_id == user.id, Wishlist.product_id == product_id))
    if item:
        db.delete(item)
        db.commit()
    return {"product_id": product_id, "saved": False}

def _norm_text(value: str) -> str:
    import unicodedata
    value = (value or "").lower()
    # Normalize Vietnamese đ/Đ as well; NFD does not decompose these letters.
    value = value.replace("đ", "d").replace("Đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", value) if unicodedata.category(c) != "Mn")


def _legacy_utc_now() -> datetime:
    """Adapt an aware UTC clock to legacy timestamp columns and wire formats."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _business_today() -> date:
    """Vietnam marketplace date (UTC+7), independent of the container's UTC clock."""
    return business_date()


def _shop_matches_area(shop, city: str | None = None, district: str | None = None) -> bool:
    if city and _norm_text(city) not in _norm_text(shop.city or ""):
        return False
    if district and _norm_text(district) not in _norm_text(
        " ".join(filter(None, [shop.district, shop.service_area]))
    ):
        return False
    return True


def _parse_vietnamese_budget(message: str) -> dict:
    """Parse Vietnamese VND amounts while retaining existing target/max/min semantics."""
    import re

    normalized = without_numeric_dates(_norm_text(message))
    digit_number = r"\d+(?:[.,]\d+)*"
    # Common one-word Vietnamese numerals cover natural phrases such as
    # “ba trăm nghìn” and “một triệu”. This is deliberately not a full
    # Vietnamese number-to-words parser.
    number_word_values = {
        "mot": Decimal("1"),
        "hai": Decimal("2"),
        "ba": Decimal("3"),
        "bon": Decimal("4"),
        "tu": Decimal("4"),
        "nam": Decimal("5"),
        "lam": Decimal("5"),
        "sau": Decimal("6"),
        "bay": Decimal("7"),
        "tam": Decimal("8"),
        "chin": Decimal("9"),
    }
    word_number = r"(?:mot|hai|ba|bon|tu|nam|lam|sau|bay|tam|chin)"
    number = rf"(?:{digit_number}|{word_number})"
    unit = r"(?:tram\s+(?:nghin|ngan)|trieu|tr|m|nghin|ngan|k|vnd|dong|d)"
    token_pattern = re.compile(
        rf"(?P<number>{number})(?:\s*(?P<unit>{unit}))?(?!\w)", re.IGNORECASE
    )
    token_full_pattern = re.compile(
        rf"(?P<number>{number})(?:\s*(?P<unit>{unit}))?", re.IGNORECASE
    )

    def amount_value(number_text: str, unit_text: str | None) -> Decimal:
        unit_text = re.sub(r"\s+", " ", (unit_text or "").strip().lower())
        scale = Decimal("1")
        if unit_text in {"trieu", "tr", "m"}:
            scale = Decimal("1000000")
        elif unit_text in {"nghin", "ngan", "k"}:
            scale = Decimal("1000")
        elif unit_text in {"tram nghin", "tram ngan"}:
            scale = Decimal("100000")

        raw = number_text
        if raw in number_word_values:
            return number_word_values[raw] * scale
        separators = [index for index, char in enumerate(raw) if char in ".,"]
        if separators:
            last_separator = separators[-1]
            decimal_places = len(raw) - last_separator - 1
            is_decimal = scale > 1 and 1 <= decimal_places <= 2
            if is_decimal:
                integer_part = re.sub(r"[.,]", "", raw[:last_separator])
                fractional_part = raw[last_separator + 1 :]
                normalized_number = f"{integer_part}.{fractional_part}"
            else:
                normalized_number = re.sub(r"[.,]", "", raw)
        else:
            normalized_number = raw
        return Decimal(normalized_number) * scale

    result = {
        "budget": None,
        "budget_mode": "target",
        "budget_min": None,
        "budget_max": None,
        "budget_strict_min": False,
    }

    # Ranges must be detected before single amounts. In Vietnamese, the unit is
    # commonly stated only after the upper value: “từ 300 đến 500 nghìn”.
    range_pattern = re.compile(
        rf"(?<!\w)(?P<first>{number}(?:\s*{unit})?)\s*(?:den|toi|[-–—])\s*"
        rf"(?P<second>{number}(?:\s*{unit})?)(?!\w)",
        re.IGNORECASE,
    )
    range_match = next(
        (
            match
            for match in range_pattern.finditer(normalized)
            if any(
                token.group("unit")
                or len(re.sub(r"[.,]", "", token.group("number"))) >= 5
                for token in (
                    token_full_pattern.fullmatch(match.group("first").strip()),
                    token_full_pattern.fullmatch(match.group("second").strip()),
                )
                if token
            )
        ),
        None,
    )
    if range_match:
        first = token_full_pattern.fullmatch(range_match.group("first").strip())
        second = token_full_pattern.fullmatch(range_match.group("second").strip())
        first_unit = first.group("unit") or second.group("unit")
        second_unit = second.group("unit") or first.group("unit")
        first_value = amount_value(first.group("number"), first_unit)
        second_value = amount_value(second.group("number"), second_unit)
        lower, upper = sorted((first_value, second_value))
        result.update(
            budget=upper,
            budget_mode="range",
            budget_min=lower,
            budget_max=upper,
        )
        return result

    qualifier_pattern = re.compile(
        r"(?<!\w)(?P<qualifier>khong\s+qua|dung\s+qua|toi\s+da|it\s+nhat|cao\s+hon|thap\s+hon|duoi|tren|<=|>=|max|tu|tam|khoang)(?!\w)"
    )
    candidates = []
    for match in token_pattern.finditer(normalized):
        raw_number = match.group("number")
        raw_unit = match.group("unit")
        prefix = normalized[: match.start()]
        qualifier_matches = list(qualifier_pattern.finditer(prefix))
        qualifier = qualifier_matches[-1].group("qualifier") if qualifier_matches else None
        if qualifier and not re.fullmatch(r"[\s:：]*(?:(?:la|muc|gia)\b[\s:：]*){0,2}",
                                          prefix[qualifier_matches[-1].end():]):
            qualifier = None
        digits = re.sub(r"[.,]", "", raw_number)
        is_word_number = raw_number in number_word_values
        plausible = bool(raw_unit) or (
            not is_word_number and (len(digits) >= 5 or qualifier is not None)
        )
        if plausible:
            candidates.append((match, qualifier))

    if not candidates:
        return result

    match, qualifier = candidates[-1]
    amount = amount_value(match.group("number"), match.group("unit"))
    if qualifier in {"duoi", "thap hon", "khong qua", "dung qua", "toi da", "max", "<="}:
        result.update(budget=amount, budget_mode="max", budget_max=amount)
    elif qualifier in {"tren", "cao hon", "it nhat", "tu", ">="}:
        result.update(budget=amount, budget_mode="min", budget_min=amount,
                      budget_strict_min=qualifier in {"tren", "cao hon"})
    else:
        # “tầm/khoảng” and an unqualified amount retain the existing soft target
        # behavior; semantic ranking may boost closeness without a hard price cap.
        result.update(budget=amount, budget_mode="target")
    return result


def _passes_hard_budget_filter(prices, budget, mode, budget_min=None, budget_max=None, *, strict_min=False) -> bool:
    """Apply max/min/range bounds to individual active-variant prices."""
    if mode == "max" and budget is not None:
        return any(price <= budget for price in prices)
    if mode == "min" and budget is not None:
        if strict_min:
            return any(price > budget for price in prices)
        return any(price >= budget for price in prices)
    if mode == "range":
        return budget_min is not None and budget_max is not None and any(
            budget_min <= price <= budget_max for price in prices
        )
    # Bare amounts and “tầm/khoảng” remain soft targets, not hard filters.
    return True


def _has_delivery_deadline(normalized: str) -> bool:
    return bool(re.search(
        r"(?<!\w)(?:giao|nhan)\s+(?:(?:hang|hoa)\s+)?(?:(?:cham\s+nhat)\s+|truoc\s+)"
        r"(?:luc\s+)?\d{1,2}(?::\d{2}|\s*(?:h(?:[0-5]\d)?|gio))(?!\w)", normalized,
    ))


_AI_CATALOG_OCCASION_ALIASES = {
    "Sinh nhật": ("sinh nhat", "hoa sinh nhat"),
    "Cưới": ("dam cuoi", "hoa cuoi", "le cuoi"),
    "Khai trương": ("khai truong",),
    "Tốt nghiệp": ("tot nghiep",),
    "Kỷ niệm": ("ky niem",),
    "Giáng sinh": ("giang sinh", "noel", "christmas"),
    "Tình yêu": ("tinh yeu", "valentine", "to tinh"),
    "8/3": ("08/03", "ngay quoc te phu nu", "quoc te phu nu"),
}


def _matches_ai_catalog_occasion(product, occasion: str) -> bool:
    tags = re.split(r"[,;|\n]|(?<!\d)/|/(?!\d)", _norm_text(product.occasion))
    accepted_tags = {_norm_text(occasion), *_AI_CATALOG_OCCASION_ALIASES[occasion]}
    return any(tag.strip() in accepted_tags for tag in tags)


def _parse_ai_context(message: str, conversation: list[dict]):
    import re
    flowers = [("hoa hong", "Hoa hồng"), ("hong do", "Hoa hồng"), ("rose", "Hoa hồng"), ("huong duong", "Hướng dương"), ("sunflower", "Hướng dương"), ("tulip", "Tulip"), ("baby", "Baby"), ("cam tu cau", "Cẩm tú cầu"), ("ly", "Ly"), ("lan", "Lan"), ("cuc", "Cúc"), ("cam chuong", "Cẩm chướng"), ("mau don", "Mẫu đơn"), ("bo hon hop", "Bó hỗn hợp"), ("lavender", "Lavender"), ("oai huong", "Lavender"), ("sen da", "Sen đá"), ("xuong rong", "Xương rồng")]
    recent = conversation[-8:]
    material = material_intent([str(turn.get("content", "")) for turn in recent
                                if turn.get("role") == "user"] + [message])
    if settings.commercial_live:
        # A new flower-and-price search starts a fresh set of filters.
        # A price-only follow-up still inherits this latest search.
        flower_names = "|".join(re.escape(alias) for alias, _ in flowers)
        explicit_flower = re.compile(rf"\b(?:{flower_names})\b")
        turns_with_current = [*recent, {"role": "user", "content": message}]
        for index in range(len(turns_with_current) - 1, -1, -1):
            turn = turns_with_current[index]
            content = str(turn.get("content", ""))
            normalized_turn = _norm_text(content)
            if (turn.get("role") == "user" and explicit_flower.search(normalized_turn)
                    and not re.search(r"\b(?:van|giu|cung khung gio|nhu tren)\b", normalized_turn)
                    and _parse_vietnamese_budget(content)["budget"] is not None):
                recent = recent[index:]
                break
    previous = [str(x.get("content", "")) for x in recent if x.get("role") == "user"]
    context = " ".join(previous + [message])
    referenced_product_ids = []
    for item in reversed(recent):
        if item.get("role") != "assistant":
            continue
        for pid in (item.get("product_ids") or []):
            try:
                referenced_product_ids.append(int(pid))
            except (TypeError, ValueError):
                pass
        if referenced_product_ids:
            break
    referenced_product_ids = list(dict.fromkeys(referenced_product_ids))
    normalized = _norm_text(context)
    current_norm = _norm_text(message)
    # A count of previously displayed bouquets is a reference, not a cart quantity.
    reference_phrase = r"\b(?:\d+\s+)?(?:bo|mau|san pham)\s+(?:ban|tro ly)\s+(?:vua\s+)?(?:gui|goi y)\b"
    quantity_context = re.sub(reference_phrase, " ", normalized) if settings.commercial_live else context
    quantity_requirement = parse_quantity_requirement(quantity_context)

    turns = [*previous, message]
    budget_reset = r"\b(?:bo|xoa) (?:gioi han gia|ngan sach)|\bkhong gioi han (?:gia|ngan sach)|\bgia nao cung duoc\b"
    parsed_budget = _parse_vietnamese_budget("")
    price_scope = None
    for turn in turns:
        normalized_turn = _norm_text(turn)
        if re.search(budget_reset, normalized_turn):
            parsed_budget = _parse_vietnamese_budget("")
            price_scope = None
        budget_update = _parse_vietnamese_budget(turn)
        if budget_update["budget"] is not None:
            price_scope = budget_scope(turn) or price_scope
            previous_mode = parsed_budget["budget_mode"]
            if (budget_update["budget_mode"] == "target" and previous_mode in {"max", "min"}
                    and re.search(r"\b(?:tang|nang|giam|ha|doi)\b", normalized_turn)
                    and not re.search(r"\b(?:khoang|tam)\b", normalized_turn)):
                budget_update["budget_mode"] = previous_mode
                budget_update[f"budget_{previous_mode}"] = budget_update["budget"]
                budget_update["budget_strict_min"] = parsed_budget["budget_strict_min"]
            parsed_budget = budget_update
    budget = parsed_budget["budget"]
    budget_mode = parsed_budget["budget_mode"]

    colors = [("do", "Đỏ"), ("hong", "Hồng"), ("vang", "Vàng"), ("trang", "Trắng"), ("xanh", "Xanh"), ("tim", "Tím"), ("pastel", "Pastel")]
    occasions = [("tinh yeu", "Tình yêu"), ("nguoi yeu", "Tình yêu"), ("ky niem", "Tình yêu"), ("sinh nhat", "Sinh nhật"), ("khai truong", "Khai trương"), ("dam cuoi", "Cưới"), ("hoa cuoi", "Cưới"), ("tang me", "Tặng mẹ"), ("hoa cho me", "Tặng mẹ"), ("tot nghiep", "Tốt nghiệp")]

    def key_pos(text, key):
        match = re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", text)
        return match.start() if match else -1

    def first_match(items, primary_text, fallback_text):
        value = next((label for key, label in items if key_pos(primary_text, key) >= 0), None)
        if value is not None:
            return value
        # For inherited context, prefer the most recently mentioned attribute.
        hits = [(key_pos(fallback_text, key), label) for key, label in items]
        return max((item for item in hits if item[0] >= 0), default=(-1, None), key=lambda x: x[0])[1]

    # A new explicit attribute in the current message overrides the old conversation context.
    rose_phrase = re.compile(r"(?<!\w)hoa\s+hong(?!\w)")
    color, flower_type = None, None
    excluded_flowers = set()
    for turn in turns:
        normalized_turn = _norm_text(turn)
        color_text = rose_phrase.sub(" ", normalized_turn)
        turn_colors = colors if "tím" in turn.lower() or re.search(r"\bmau\s+tim\b", color_text) else [
            entry for entry in colors if entry[0] != "tim"
        ]
        if re.search(r"\b(?:bo dieu kien mau|bo loc mau|mau nao cung duoc)\b", normalized_turn):
            color = None
        else:
            color = first_match(turn_colors, color_text, "") or color
        if re.search(r"\b(?:bo dieu kien loai hoa|bo loc loai hoa|loai hoa nao cung duoc)\b", normalized_turn):
            flower_type = None
            excluded_flowers.clear()
            continue
        positive_text = normalized_turn
        for alias, label in sorted(flowers, key=lambda entry: -len(entry[0])):
            excluded = r"\b(?:khong (?:chon |lay |muon |mua |can )?|loai tru |tru |bo qua )" + re.escape(alias) + r"\b"
            if re.search(excluded, positive_text):
                excluded_flowers.add(label)
                positive_text = re.sub(excluded, " ", positive_text)
                if flower_type == label:
                    flower_type = None
        mentioned = first_match(flowers, positive_text, "")
        if mentioned:
            flower_type = mentioned
            excluded_flowers.discard(mentioned)
    catalog_occasion = None
    if settings.commercial_live:
        event_phrases = [(alias, event) for event, aliases in _AI_CATALOG_OCCASION_ALIASES.items()
                         if event != "8/3" for alias in aliases]
        occasion = None
        for turn in reversed(turns):
            # Accent folding turns both "cuối" and "cưới" into "cuoi".
            turn_norm = _norm_text(re.sub(r"\bcuối\b", " ", turn, flags=re.IGNORECASE))
            if "cưới" not in turn.casefold():
                turn_norm = re.sub(r"\bcuoi(?=\s+(?:tuan|thang|nam|ngay)\b)", " ", turn_norm)
            catalog_occasion = "8/3" if womens_day_occasion(turn) else first_match(event_phrases, "", turn_norm)
            turn_occasion = catalog_occasion or first_match(occasions, turn_norm, "")
            if turn_occasion:
                occasion = turn_occasion
                break
    else:
        occasion = first_match(occasions, current_norm, normalized)
    # One taxonomy contract for text, semantic, hybrid and image candidates.
    # Ordinary conversational words are not catalogue AND terms; only the
    # explicit species, palette and composition intent is carried here.
    catalog_intent = dict(required_species=[], excluded_species=[], colors=[], pure_species=False)
    for turn in turns:
        update_intent = catalog_query_intent(turn)
        normalized_turn = _norm_text(turn)
        if re.search(r"\b(?:bo dieu kien loai hoa|bo loc loai hoa|loai hoa nao cung duoc)\b", normalized_turn):
            catalog_intent.update(required_species=[], excluded_species=[], pure_species=False)
        if update_intent['required_species']:
            catalog_intent['required_species'] = update_intent['required_species']
            catalog_intent['pure_species'] = update_intent['pure_species']
            canonical_species = update_intent['required_species'][0]
            flower_type = next((label for alias,label in flowers
                                if canonical_species in catalog_query_intent(alias)['required_species']),
                               FLOWER_LABELS.get(canonical_species, flower_type))
        elif update_intent['pure_species']:
            catalog_intent['pure_species'] = True
        catalog_intent['excluded_species'] = sorted(set(catalog_intent['excluded_species']) |
                                                    set(update_intent['excluded_species']))
        if update_intent['colors']:
            catalog_intent['colors'] = update_intent['colors']
        if re.search(r"\b(?:bo dieu kien mau|bo loc mau|mau nao cung duoc)\b", normalized_turn):
            catalog_intent['colors'] = []

    district_aliases = [
        ("nam tu liem", "Nam Từ Liêm"),
        ("hai chau", "Hải Châu"),
        ("ninh kieu", "Ninh Kiều"),
        ("quan 3", "Quận 3"),
    ]
    district = first_match(district_aliases, current_norm, normalized)
    city_aliases = [
        ("ha noi", "Hà Nội"), ("hanoi", "Hà Nội"),
        ("ho chi minh", "Hồ Chí Minh"), ("sai gon", "Hồ Chí Minh"), ("saigon", "Hồ Chí Minh"),
        ("da nang", "Đà Nẵng"), ("hai phong", "Hải Phòng"), ("can tho", "Cần Thơ"),
        ("nha trang", "Nha Trang"), ("hue", "Huế"), ("da lat", "Đà Lạt"),
        ("vung tau", "Vũng Tàu"), ("bien hoa", "Biên Hòa"), ("binh duong", "Bình Dương"),
    ]
    city = first_match(city_aliases, current_norm, normalized)
    if city is None and district is None:
        # Generic "ở <city>" / "tai <city>" support for arbitrary city names.
        m_city = re.search(r"(?<!\w)(?:o|tai|tại|ở)\s+([a-zA-ZÀ-ỹĐđ][a-zA-ZÀ-ỹĐđ .-]{1,48}?)(?=\s+(?:dưới|trên|không|giao|có|cho|và)|[,.!?]|$)", message, re.IGNORECASE)
        if m_city:
            raw_city = m_city.group(1).strip(" .,-")
            if raw_city:
                city = raw_city.title()

    today = _business_today()
    requested_date = None
    date_label = None
    for turn in turns:
        date_text = _norm_text(turn)
        if "hom nay" in date_text:
            requested_date, date_label = today, "hôm nay"
            continue
        if re.search(r"\b(?:ngay mai|giao mai|nhan mai)\b|^mai$", date_text):
            requested_date, date_label = today + timedelta(days=1), "ngày mai"
            continue
        if "ngay kia" in date_text:
            requested_date, date_label = today + timedelta(days=2), "ngày kia"
            continue
        numeric_date = numeric_delivery_date(turn, today, gift_days={WOMENS_DAY})
        if numeric_date is not None:
            requested_date = numeric_date
            date_label = requested_date.strftime("%d/%m/%Y")

    comparison = any(k in current_norm for k in ["so sanh", "khac nhau", "nen chon gi", "chon gi", "compare"])
    positions = [int(match) for match in re.findall(r"\b(?:mau|sp|san pham)\s*(?:thu)?\s*(\d+)", current_norm)]
    followup_index = positions[0] if positions else None
    asks_delivery = any(k in current_norm for k in ["giao", "nhan", "ngay nao", "khi nao", "bao gio"])
    delivery_type = None
    for turn in turns:
        delivery_text = _norm_text(turn)
        if re.search(r"\b(?:giao thuong|giao tieu chuan|khong can giao nhanh)\b", delivery_text):
            delivery_type = "STANDARD"
        elif re.search(r"\b(?:express|hoa toc)\b", delivery_text):
            delivery_type = "EXPRESS"
        elif "giao nhanh" in delivery_text:
            delivery_type = "FAST"
    time_pattern = r"(?<![\w:/])(?:luc\s*)?(\d{1,2})(?::([0-5]\d)|\s*(?:h|gio)([0-5]\d)?)(?!\w)"
    if settings.commercial_live:
        time_pattern += r"(?:\s+(sang|trua|chieu|toi))?"
    requested_time_slot = None
    unsupported_time = False
    delivery_deadline = False
    for turn in turns:
        time_text = _norm_text(turn)
        times = list(re.finditer(time_pattern, time_text))
        if re.search(r"\b(?:bo khung gio|bo gio giao|gio nao cung duoc)\b", time_text):
            requested_time_slot, unsupported_time, delivery_deadline = None, False, False
        if not times:
            continue
        delivery_deadline = _has_delivery_deadline(time_text)
        hour_text, minute, hour_minutes, *period = times[-1].groups()
        hour = int(hour_text)
        if period and period[0] in {"trua", "chieu", "toi"} and 1 <= hour < 12:
            hour += 12
        requested_time_slot = None
        unsupported_time = False
        if delivery_deadline:
            continue
        if hour < 24 and int(minute or hour_minutes or 0) == 0:
            requested_time_slot = f"{hour:02d}:00-{hour + 1:02d}:00"
        else:
            unsupported_time = True
    asks_reviews = any(k in current_norm for k in ["danh gia", "review", "uy tin", "nhieu nguoi danh gia"])

    sort_preference = None
    # current_norm is accent-free, so compare against normalized phrases only.
    if any(k in current_norm for k in ["re hon", "gia thap", "gia re", "re nhat"]):
        sort_preference = "price"
    elif any(k in current_norm for k in ["nhieu danh gia", "nhieu review", "nhieu nguoi danh gia"]):
        sort_preference = "reviews"
    elif any(k in current_norm for k in ["danh gia cao", "rating cao", "diem cao"]):
        sort_preference = "rating"

    counted_budget = not settings.academic_demo and budget is not None and quantity_requirement.status == "CLEAR"
    return {"context": context, "normalized": normalized, "current_norm": current_norm,
            "budget": budget, "budget_mode": budget_mode,
            "budget_min": parsed_budget["budget_min"], "budget_max": parsed_budget["budget_max"],
            "budget_strict_min": parsed_budget["budget_strict_min"],
            "budget_order_total": counted_budget and price_scope == "order_total",
            "budget_unit_clarification": counted_budget and price_scope in {"explicit_unit", "ambiguous"},
            "color": color, "flower_type": flower_type, "occasion": occasion, "city": city,
            "catalog_occasion": catalog_occasion, "material": material,
            "excluded_flowers": sorted(excluded_flowers), "catalog_intent": catalog_intent,
            "district": district,
            "requested_date": requested_date, "date_label": date_label,
            "requested_time_slot": None if delivery_deadline else requested_time_slot, "delivery_type": delivery_type,
            "delivery_deadline": delivery_deadline, "unsupported_time": unsupported_time,
             "quantity_requirement": quantity_requirement,
            "comparison": comparison, "asks_delivery": asks_delivery, "asks_reviews": asks_reviews,
            "references_group": bool(settings.commercial_live and re.search(reference_phrase, current_norm)),
            "referenced_product_ids": referenced_product_ids, "followup_index": followup_index,
            "comparison_positions": positions if comparison else [],
            "sort_preference": sort_preference}


def _review_score(product) -> float:
    return float(product.rating or 0) if product.review_count else 0.0


def _ai_reference_filter(ctx):
    references = ctx["referenced_product_ids"]
    positions = ctx["comparison_positions"]
    if not positions and ctx["followup_index"] is not None:
        positions = [ctx["followup_index"]]
    if positions:
        if any(not 1 <= position <= len(references) for position in positions):
            return set()
        return {references[position - 1] for position in positions}
    if references and (ctx.get("references_group") or ctx["comparison"] or ctx["sort_preference"] or any(
        word in ctx["current_norm"] for word in ("mau nay", "mau do", "cai nay", "sang hon", "express")
    )):
        return set(references)
    return None


def _matches_ai_flower_type(product, hay: str, requested_type: str) -> bool:
    kind = _norm_text(requested_type)
    return catalog_matches(parse_catalog_query(kind)[0],
        tuple(getattr(product,field,None) for field in ('name','description','flower_type','occasion','color')),
        flower=getattr(product,'flower_type',None), color=getattr(product,'color',None))


def _matches_catalog_intent(product, ctx):
    material = ctx.get("material")
    if material is not None and not material.allows(getattr(product, "material_type", None)):
        return False
    return catalog_constraints(ctx.get('catalog_intent', {}),
        tuple(getattr(product,field,None) for field in ('name','description','flower_type','occasion','color')),
        flower=getattr(product,'flower_type',None), color=getattr(product,'color',None))


def _primary_catalog_flower(product, requested_type):
    if not requested_type:
        return True
    leading_type = (product.flower_type or product.name).split(",", 1)[0]
    if settings.commercial_live:
        from ..services.catalog_search import flower_components
        leading_type = flower_components(product.flower_type or product.name)[0]
        color = getattr(product,'color',None)
        return catalog_matches(parse_catalog_query(requested_type)[0], (product.name,"",leading_type,"",color), flower=leading_type,color=color)
    return _matches_ai_flower_type(product, _norm_text(leading_type), requested_type)


def _assistant_material_reply(ctx, cards, reply):
    material = ctx.get("material")
    if material is None:
        return reply
    if not cards and (material.required or material.excluded):
        return f"{material.missing_reply()} {reply}"
    if cards and material.preferred and any(card.material_type != material.preferred for card in cards):
        return f"{reply} Chất liệu ưu tiên là {MATERIAL_LABELS[material.preferred]}. Các mẫu khác được ghi rõ chất liệu để bạn cân nhắc."
    return reply


def _product_ai_card(product, db: Session, requested_date=None, reason=None, *, variants=None, availability_snapshot=None):
    if variants is None:
        variants = [v for v in (product.variants or []) if v.is_active]
    min_price = min((v.price for v in variants), default=product.base_price)
    max_price = max((v.price for v in variants), default=product.base_price)
    stock = sum(max(sellable_stock(v, requested_date or _business_today()) or 0, 0) for v in variants if v.availability_type in {"IN_STOCK","SAME_DAY"})
    delivery_available = None; earliest = None; delivery_label = "Chưa chọn ngày giao"
    if requested_date:
        active = [v for v in variants if v.is_active]
        checks = [availability_for_variant(v, requested_date, db, snapshot=availability_snapshot) for v in active]
        delivery_available = any(x[0] for x in checks)
        earliest = min((x[1] for x in checks if x[1]), default=None)
        if delivery_available: delivery_label = f"Có thể giao {requested_date.strftime('%d/%m')}"
        elif earliest and earliest > requested_date: delivery_label = f"Sớm nhất {earliest.strftime('%d/%m')}"
        else: delivery_label = f"Chưa có suất giao {requested_date.strftime('%d/%m')}"
    variant_cards = []
    for v in variants[:6]:
        item = {"id": v.id, "sku": getattr(v, "sku", None), "image_urls": getattr(v, "image_urls", None) or [],
                "name": v.name, "price": v.price, "stock_quantity": sellable_stock(v, requested_date or _business_today()),
                "availability_type": v.availability_type}
        if requested_date:
            ok, earliest_v, remaining, reason_v = availability_for_variant(v, requested_date, db, snapshot=availability_snapshot)
            item.update({"available": ok, "remaining_capacity": remaining, "earliest_available_date": earliest_v, "availability_reason": reason_v})
        variant_cards.append(item)
    sale_fields={}
    if settings.commercial_live:
        if 'public_ai_sales' not in db.info:
            ids=list(db.scalars(select(Product.id).where(Product.status=='ACTIVE').limit(5000)))
            db.info['public_ai_sales']=verified_quantities(db,ids)[0]
            db.info['public_ai_sales_ids']=set(ids)
        if product.id not in db.info['public_ai_sales_ids']:
            extra=verified_quantities(db,[product.id])[0]
            db.info['public_ai_sales'].update(extra)
            db.info['public_ai_sales'].uncertain.update(extra.uncertain)
            db.info['public_ai_sales_ids'].add(product.id)
        sale_fields=sales_view(db.info['public_ai_sales'],product.id)
    return AIProductCard(**sale_fields,material_type=getattr(product,'material_type',None),id=product.id, name=product.name, shop_id=product.shop_id, shop_name=product.shop.name if product.shop else None, shop_city=product.shop.city if product.shop else None, shop_district=product.shop.district if product.shop else None, base_price=product.base_price, image_url=product.image_url, image_urls=product.image_urls or [], description=product.description, flower_type=product.flower_type, color=product.color, occasion=product.occasion, rating=product.rating, review_count=product.review_count or 0, min_price=min_price, max_price=max_price, stock_quantity=stock, delivery_available=delivery_available, requested_delivery_date=requested_date, earliest_delivery_date=earliest, delivery_label=delivery_label, variants=variant_cards, recommendation_reason=reason)


def _quantity_eligibility(product, requirement: QuantityRequirement, db: Session, requested_date=None, *, availability_snapshot=None):
    """Verify the requested sellable variant and its stock/capacity as one unit."""
    variants = [variant for variant in (product.variants or []) if variant.is_active]
    if requirement.status == "NOT_SPECIFIED":
        return {
            "eligible_to_order": None, "eligibility_status": "NOT_VERIFIED",
            "eligibility_reason": "QUANTITY_NOT_SPECIFIED",
            "eligibility_message": "Hãy nêu số lượng và đơn vị để xác nhận khả năng đặt hàng.",
            "selected_variant": None, "order_quantity": None,
        }
    if requirement.status != "CLEAR":
        return {
            "eligible_to_order": False, "eligibility_status": "QUANTITY_UNIT_UNCLEAR",
            "eligibility_reason": "QUANTITY_UNIT_UNCLEAR",
            "eligibility_message": "Chưa xác định được đơn vị của số lượng; vui lòng nói rõ bông, bó hoặc sản phẩm.",
            "selected_variant": None, "order_quantity": None,
        }
    if not variants:
        return {
            "eligible_to_order": False, "eligibility_status": "VARIANT_DATA_MISSING",
            "eligibility_reason": "VARIANT_DATA_MISSING",
            "eligibility_message": "Sản phẩm chưa có biến thể bán hàng để kiểm tra.",
            "selected_variant": None, "order_quantity": None,
        }

    matches = match_quantity_variants(variants, requirement)
    if not matches:
        return {
            "eligible_to_order": False, "eligibility_status": "NO_MATCHING_VARIANT",
            "eligibility_reason": "NO_MATCHING_VARIANT",
            "eligibility_message": "Sản phẩm không có biến thể được mô tả phù hợp với số lượng/đơn vị yêu cầu.",
            "selected_variant": None, "order_quantity": None,
        }

    match = matches[0]
    variant = match.variant
    required_days = max(getattr(variant, "minimum_preorder_days", None) or 0,
                        getattr(variant, "preparation_time_days", None) or 0)
    check_date = requested_date or (_business_today() + timedelta(days=required_days))
    ok, earliest, remaining, reason = availability_for_variant(
        variant, check_date, db, quantity=match.order_quantity, strict=True, snapshot=availability_snapshot,
    )
    availability_type = str(getattr(variant, "availability_type", None) or "UNKNOWN").upper()
    status_for_reason = {
        "stock": ("INSUFFICIENT_STOCK", "INSUFFICIENT_STOCK", "Tồn kho của biến thể không đủ số lượng yêu cầu."),
        "stock_unknown": ("STOCK_UNKNOWN", "STOCK_UNKNOWN", "Chưa có dữ liệu tồn kho đáng tin cậy cho biến thể."),
        "preorder_window": ("PREORDER_LEAD_TIME_NOT_MET", "PREORDER_LEAD_TIME_NOT_MET", "Ngày nhận sớm hơn thời gian chuẩn bị tối thiểu."),
        "calendar_missing": ("PREORDER_SCHEDULE_UNAVAILABLE", "PREORDER_SCHEDULE_UNAVAILABLE", "Chưa có lịch nhận đặt trước cho ngày được kiểm tra."),
        "capacity": ("CAPACITY_UNAVAILABLE", "CAPACITY_UNAVAILABLE", "Công suất của biến thể không đủ cho số lượng yêu cầu."),
        "availability_unknown": ("AVAILABILITY_UNKNOWN", "AVAILABILITY_UNKNOWN", "Không xác định được trạng thái cung ứng của biến thể."),
    }
    if ok:
        state = availability_type if availability_type in {"IN_STOCK", "PRE_ORDER", "MADE_TO_ORDER", "SAME_DAY"} else "AVAILABILITY_UNKNOWN"
        return {
            "eligible_to_order": state in {"IN_STOCK", "PRE_ORDER", "MADE_TO_ORDER", "SAME_DAY"},
            "eligibility_status": state,
            "eligibility_reason": None if state != "AVAILABILITY_UNKNOWN" else "AVAILABILITY_UNKNOWN",
            "eligibility_message": "Đã kiểm tra biến thể và số lượng theo tồn kho/lịch hiện có." if state != "AVAILABILITY_UNKNOWN" else "Không xác định được trạng thái cung ứng của biến thể.",
            "selected_variant": variant, "order_quantity": match.order_quantity,
            "earliest_available_date": earliest, "remaining_capacity": remaining,
        }
    status, reason_code, message = status_for_reason.get(
        reason, ("AVAILABILITY_UNKNOWN", "AVAILABILITY_UNKNOWN", "Chưa xác minh được khả năng cung ứng của biến thể."),
    )
    return {
        "eligible_to_order": False, "eligibility_status": status,
        "eligibility_reason": reason_code, "eligibility_message": message,
        "selected_variant": variant, "order_quantity": match.order_quantity,
        "earliest_available_date": earliest, "remaining_capacity": remaining,
    }


def _apply_quantity_eligibility(card: AIProductCard, requirement: QuantityRequirement, decision: dict):
    selected = decision.get("selected_variant")
    variants = [
        {**variant, "selected": bool(selected and variant.get("id") == selected.id)}
        for variant in card.variants
    ]
    if selected and not any(variant.get("id") == selected.id for variant in variants):
        variants = variants[:5] + [{
            "id": selected.id, "name": selected.name, "price": selected.price,
            "stock_quantity": sellable_stock(selected, card.requested_delivery_date or _business_today()),
            "availability_type": selected.availability_type, "selected": True,
        }]
    return card.model_copy(update={
        "eligible_to_order": decision["eligible_to_order"],
        "eligibility_status": decision["eligibility_status"],
        "eligibility_reason": decision["eligibility_reason"],
        "eligibility_message": decision["eligibility_message"],
        "requested_quantity": requirement.quantity,
        "requested_unit": requirement.unit,
        "requested_unit_was_explicit": requirement.unit_was_explicit if requirement.quantity is not None else None,
        "requested_stems_per_bouquet": requirement.stems_per_bouquet,
        "selected_variant_id": getattr(selected, "id", None),
        "selected_variant_name": getattr(selected, "name", None),
        "selected_variant_order_quantity": decision.get("order_quantity"),
        "variants": variants,
    })


def _eligible_ai_variants(variants, ctx, quantity_decision, db, *, availability_snapshot=None):
    if ctx.get("budget_unit_clarification"):
        return []
    selected_variant = quantity_decision["selected_variant"]
    order_quantity = quantity_decision.get("order_quantity")
    if ctx["quantity_requirement"].status == "CLEAR":
        if (not quantity_decision["eligible_to_order"] or selected_variant is None
                or type(order_quantity) is not int or order_quantity < 1):
            return []
        variants = [selected_variant]
    elif ctx["quantity_requirement"].status != "NOT_SPECIFIED":
        return []

    quantity = order_quantity or 1
    available = []
    dates_open = not (ctx["requested_date"] or ctx["requested_time_slot"] or ctx["delivery_type"])
    for variant in variants:
        price = variant.price
        if ctx.get("budget_order_total"):
            try:
                price = budget_price(price, quantity, order_total=True)
            except ValueError:
                continue
        if not _passes_hard_budget_filter(
            [price], ctx["budget"], ctx["budget_mode"], ctx["budget_min"], ctx["budget_max"],
            strict_min=ctx.get("budget_strict_min", False),
        ):
            continue
        day = ctx["requested_date"] or _business_today()
        if (settings.commercial_live and dates_open and ctx["quantity_requirement"].status == "NOT_SPECIFIED"
                and variant.availability_type == "MADE_TO_ORDER"):
            # Catalog advice can show a made-to-order option before the customer
            # specifies a date and quantity, with eligibility still unverified.
            available.append(variant)
            continue
        if dates_open:
            day += timedelta(days=max(variant.minimum_preorder_days or 0, variant.preparation_time_days or 0))
        if availability_for_variant(variant, day, db, quantity=quantity, strict=True, snapshot=availability_snapshot)[0]:
            available.append(variant)
    return available


@router.post("/ai/chat", response_model=AIChatOut)
def ai_chat(payload: AIChatMessageIn, db: Session = Depends(get_db)):
    if _standalone_container_request(payload.message):
        return _standalone_container_reply()
    return _deterministic_chat(payload, db, strict_recommendations=True)


def _standalone_container_request(message: str) -> bool:
    """Distinguish a container on its own from flowers arranged in a container."""
    import unicodedata

    # Accent folding otherwise treats "rộng" (wide) as "rỗng" (empty).
    text = unicodedata.normalize("NFC", message).casefold()
    text = _norm_text(re.sub(r"\brộng\b", "wide", text))
    requests = re.finditer(
        r"\b(?:binh|lo|chau)(?: hoa| cay)?(?: thuy tinh| pha le| su| gom| nhua| dat nung)?"
        r"\s+(?:rong|rieng|khong (?:kem|co|can) hoa)\b",
        text,
    )
    return any(
        not re.search(r"\b(?:trong|vao|cam|bay)\s+$", text[:match.start()])
        for match in requests
    )


def _standalone_container_reply() -> AIChatOut:
    return AIChatOut(
        intent="NO_MATCH",
        reply="Trợ lý đang tìm mẫu hoa trong danh mục và chưa xác nhận được bình, lọ hoặc chậu bán riêng. "
              "Bạn có thể hỏi trực tiếp cửa hàng về phụ kiện.",
    )


def _deterministic_chat(payload: AIChatMessageIn, db: Session, *, strict_recommendations=False, context=None):
    ctx = context if context is not None else _parse_ai_context(payload.message, payload.conversation)
    if ctx.get("budget_unit_clarification"):
        return AIChatOut(intent="QUANTITY_CLARIFICATION",
                         reply="Bạn xác nhận giúp mình tổng ngân sách tiền hoa cho số lượng cần đặt.")
    if ctx["delivery_deadline"] or ctx["unsupported_time"]:
        return AIChatOut(
            intent="DELIVERY_CLARIFICATION",
            reply="Mình chưa thể xác nhận giao trước giờ bạn yêu cầu. Hãy chọn ngày và khung giao cụ thể để kiểm tra lịch của cửa hàng.",
        )
    current = ctx["current_norm"]
    intent = "PRODUCT_SEARCH"
    if ctx["comparison"]: intent = "COMPARISON"
    elif "shop" in current or "cua hang" in current: intent = "SHOP_SEARCH"
    elif any(x in current for x in ["don hang", "don cua toi", "trang thai don"]): intent = "ORDER_SUPPORT"
    elif any(x in current for x in ["tu van", "goi y", "nen chon", "phu hop"]): intent = "RECOMMENDATION"
    elif any(x in current for x in ["mua", "dat", "gio hang"]): intent = "SHOPPING_ASSIST"

    stmt = select(Product).options(selectinload(Product.shop), selectinload(Product.variants), selectinload(Product.options)).join(Shop).where(Product.status == "ACTIVE", Shop.status == "ACTIVE")
    rows = db.scalars(stmt).all()
    if strict_recommendations and not (ctx["flower_type"] or ctx["excluded_flowers"]):
        catalog_types = {product.flower_type for product in rows if product.flower_type}
        ctx["flower_type"] = next((
            kind for kind in sorted(catalog_types, key=lambda kind: (-len(kind), kind))
            if re.search(r"(?<!\w)" + re.escape(_norm_text(kind)) + r"(?!\w)", current)
        ), None)
        generic_terms = {
            "can", "cho", "co", "cuoi", "dep", "de", "den", "duoi", "giao", "gia", "gi", "do",
            "hom", "khi", "khai", "khoang", "loai", "mau", "nao", "nay", "ngay", "nhan", "o",
            "phu", "re", "sang", "sinh", "tai", "tam", "tang", "thanh", "the", "tu", "tuoi", "vang", "trang", "xanh", "tim", "pastel",
        }
        if settings.commercial_live:
            generic_terms.update({"ma", "minh", "ban", "duoc", "voi", "tam", "bat", "xin", "nay", "ay", "gio"})
            generic_terms.update(alias.split()[0] for aliases in _AI_CATALOG_OCCASION_ALIASES.values() for alias in aliases)
        modifier = re.search(r"\bhoa\s+([a-z]+)", current)
        if not ctx["flower_type"] and modifier and modifier.group(1) not in generic_terms | {"sap"}:
            return AIChatOut(intent="FLOWER_CLARIFICATION", reply="Mình chưa xác nhận được loại hoa bạn yêu cầu trong danh mục.")
    shop_rows = db.scalars(select(Shop).where(Shop.status == "ACTIVE").order_by(Shop.id)).all()
    if ctx["city"] or ctx["district"]:
        shop_rows = [x for x in shop_rows if _shop_matches_area(x, ctx["city"], ctx["district"])]
    shop_cards = [AIShopCard(id=x.id, seller_id=x.seller_id, name=x.name, description=x.description, rating=x.rating) for x in shop_rows[:8]]
    scored = []
    delivery_constraint = bool(ctx["requested_date"] or ctx["requested_time_slot"] or ctx["delivery_type"])
    delivery_date = ctx["requested_date"] or _business_today()
    quantity_requirement = ctx["quantity_requirement"]
    catalog_occasion = ctx.get("catalog_occasion")
    if strict_recommendations and ctx["delivery_type"] in {"EXPRESS", "FAST"}:
        return AIChatOut(intent="DELIVERY_CLARIFICATION",
                         reply="Cần xác minh địa chỉ và năng lực giao nhanh trước khi gợi ý sản phẩm.")
    if strict_recommendations and quantity_requirement.status == "UNIT_UNCLEAR":
        return AIChatOut(intent="QUANTITY_CLARIFICATION",
                         reply="Bạn muốn đặt bao nhiêu bông, bó hoặc sản phẩm?")

    for product in rows:
        if strict_recommendations and not any((ctx["flower_type"], ctx["excluded_flowers"], ctx["occasion"], ctx["color"],
                ctx["material"].required, ctx["material"].excluded, ctx["material"].preferred,
                ctx["referenced_product_ids"], re.search(r"\b(?:hoa|bo qua|lang qua)\b", current))):
            continue
        if not _matches_catalog_intent(product, ctx):
            continue
        if catalog_occasion and not _matches_ai_catalog_occasion(product, catalog_occasion):
            continue
        if not _shop_matches_area(product.shop, ctx["city"], ctx["district"]):
            continue
        variants = [v for v in product.variants if v.is_active]
        if not variants and quantity_requirement.status == "NOT_SPECIFIED":
            continue
        min_price = min((v.price for v in variants), default=product.base_price)
        hay = _norm_text(" ".join(filter(None, [product.name, product.description, product.flower_type, product.color, product.occasion])))
        score = 0; reasons = []
        flower_source = _norm_text(product.flower_type or product.name)
        if any(_matches_ai_flower_type(product, flower_source, kind) for kind in ctx["excluded_flowers"]):
            continue
        if ctx["flower_type"]:
            flower_source = _norm_text(product.flower_type or product.name) if strict_recommendations else hay
            if _matches_ai_flower_type(product, flower_source, ctx["flower_type"]): score += 8; reasons.append(ctx["flower_type"])
            else: continue
        if ctx["color"]:
            color_source = _norm_text(product.color or product.name) if strict_recommendations else hay
            if re.search(r"(?<!\w)" + re.escape(_norm_text(ctx["color"])) + r"(?!\w)", color_source):
                score += 5; reasons.append(ctx["color"])
            else: continue
        occasion_matches = bool(catalog_occasion or (ctx["occasion"] and _norm_text(ctx["occasion"]) in hay))
        if occasion_matches:
            score += 4
            reasons.append(ctx["occasion"])

        quantity_decision = _quantity_eligibility(
            product, quantity_requirement, db, ctx["requested_date"],
        )

        if strict_recommendations:
            variants = _eligible_ai_variants(variants, ctx, quantity_decision, db)
            if not variants:
                continue
            min_price = min(variant.price for variant in variants)

        matched = []
        if ctx["city"] or ctx["district"]: matched.append("khu vực")
        if ctx["flower_type"]: matched.append("loại hoa")
        if ctx["color"]: matched.append("màu sắc")
        if occasion_matches: matched.append("dịp tặng")

        eligible_to_order = quantity_decision["eligible_to_order"]
        eligibility_reason = quantity_decision["eligibility_reason"]
        if delivery_constraint:
            if quantity_requirement.status == "CLEAR":
                delivery_available = bool(quantity_decision["eligible_to_order"])
            elif quantity_requirement.status == "NOT_SPECIFIED":
                delivery_available = any(
                    availability_for_variant(variant, delivery_date, db, quantity=1)[0]
                    for variant in variants
                )
            else:
                delivery_available = False

            if not delivery_available and quantity_requirement.status == "NOT_SPECIFIED":
                continue
            if ctx["requested_date"]:
                score += 4
                reasons.append(f"giao {ctx['date_label']}")
                matched.append("ngày giao và tồn/năng lực biến thể")

            if delivery_available:
                delivery_failure = None
                if ctx["delivery_type"] == "EXPRESS" and not product.shop.express_enabled:
                    delivery_failure = ("EXPRESS_UNAVAILABLE", "Shop chưa bật giao nhanh.")
                else:
                    configured_slots = db.scalars(select(DeliverySlot).where(
                        DeliverySlot.shop_id == product.shop_id,
                        DeliverySlot.is_active.is_(True),
                    ).order_by(DeliverySlot.time_slot)).all()
                    requested_slots = (
                        [ctx["requested_time_slot"]]
                        if ctx["requested_time_slot"] else ([slot.time_slot for slot in configured_slots]
                            or (DEFAULT_DELIVERY_SLOTS if settings.commercial_live else []))
                    )
                    slot_states = [
                        _shop_slot_state(
                            product.shop, delivery_date, slot, db, ctx["delivery_type"] or "STANDARD",
                            allow_bootstrap_defaults=settings.commercial_live,
                        )
                        for slot in requested_slots
                    ]
                    if not any(state[0] for state in slot_states):
                        delivery_failure = ("NO_DELIVERY_CAPACITY", "Shop không còn khung giờ/công suất phù hợp.")
                if delivery_failure:
                    if quantity_requirement.status == "NOT_SPECIFIED":
                        continue
                    eligible_to_order = False
                    eligibility_reason = delivery_failure[0]
                    quantity_decision = {
                        **quantity_decision,
                        "eligible_to_order": False,
                        "eligibility_status": "DELIVERY_UNAVAILABLE",
                        "eligibility_reason": delivery_failure[0],
                        "eligibility_message": delivery_failure[1],
                    }
                elif quantity_requirement.status == "CLEAR":
                    eligible_to_order = True
                    if ctx["requested_time_slot"]:
                        matched.append("khung giờ và công suất shop")
                    elif ctx["requested_date"] or ctx["delivery_type"]:
                        matched.append("khả năng giao và công suất shop")
            elif quantity_requirement.status != "CLEAR":
                eligible_to_order = quantity_decision["eligible_to_order"]
                eligibility_reason = quantity_decision["eligibility_reason"]

            if ctx["delivery_type"] == "EXPRESS" and quantity_requirement.status == "CLEAR" and eligible_to_order:
                # This unauthenticated deterministic chat fallback has no
                # customer address context, so it cannot claim Express eligibility.
                eligible_to_order = False
                eligibility_reason = "LOCATION_REQUIRED"
                quantity_decision = {
                    **quantity_decision, "eligible_to_order": False,
                    "eligibility_status": "LOCATION_REQUIRED",
                    "eligibility_reason": "LOCATION_REQUIRED",
                    "eligibility_message": "Cần địa chỉ giao có tọa độ để xác nhận Express.",
                }

        if quantity_decision.get("selected_variant"):
            matched.append("số lượng/đơn vị và biến thể")

        if ctx["budget"] is not None:
            selected_variant = quantity_decision.get("selected_variant")
            prices = [selected_variant.price] if selected_variant else ([v.price for v in variants] or [min_price])
            if ctx.get("budget_order_total"):
                order_quantity = quantity_decision.get("order_quantity")
                if selected_variant is None or type(order_quantity) is not int or order_quantity < 1:
                    continue
                prices = [budget_price(selected_variant.price, order_quantity, order_total=True)]
            budget_ok = _passes_hard_budget_filter(
                prices, ctx["budget"], ctx["budget_mode"], ctx["budget_min"], ctx["budget_max"],
                strict_min=ctx.get("budget_strict_min", False),
            )
            if ctx["budget_mode"] == "target":
                budget_ok = min(prices) <= ctx["budget"]
            if budget_ok: score += 5; reasons.append(f"từ {min_price:,.0f}đ")
            if budget_ok and ctx["budget_mode"] != "target":
                matched.append("ngân sách")
        score += _review_score(product) * 0.4 + min(int(product.review_count or 0), 500) / 500
        if quantity_requirement.status == "NOT_SPECIFIED":
            eligible_to_order = None
        if strict_recommendations and delivery_constraint and not delivery_available:
            continue
        if strict_recommendations and delivery_constraint and eligible_to_order is False:
            continue
        if ctx["budget"] is None or ctx["budget_mode"] == "target" or budget_ok:
            scored.append((score, product, reasons, eligible_to_order, eligibility_reason,
                           matched, quantity_decision, variants, min_price))

    # Follow-up questions should stay anchored to the products shown in the previous AI turn.
    allowed_ids = _ai_reference_filter(ctx)
    if allowed_ids is not None:
        scored = [row for row in scored if row[1].id in allowed_ids]

    if ctx["sort_preference"] == "price":
        scored.sort(key=lambda row: (
            budget_price(row[-1], row[-3]["order_quantity"], order_total=True)
            if ctx.get("budget_order_total") else row[-1],
            -_review_score(row[1]),
        ))
    elif ctx["sort_preference"] == "reviews":
        scored.sort(key=lambda x: int(x[1].review_count or 0), reverse=True)
    elif ctx["sort_preference"] == "rating":
        scored.sort(key=lambda x: _review_score(x[1]), reverse=True)
    elif settings.commercial_live and ctx["budget"] is not None and ctx["budget_mode"] == "target" and not ctx["occasion"]:
        scored.sort(key=lambda row: (
            not _primary_catalog_flower(row[1], ctx["flower_type"]),
            min((abs((budget_price(variant.price, row[-3]["order_quantity"], order_total=True)
                      if ctx.get("budget_order_total") else variant.price) - ctx["budget"])
                 for variant in row[-2]), default=abs(row[-1] - ctx["budget"])),
            -row[0],
        ))
    else:
        scored.sort(key=lambda x: x[0], reverse=True)
    preferred_material = ctx["material"].preferred
    if preferred_material and not ctx["sort_preference"]:
        scored.sort(key=lambda row: row[1].material_type != preferred_material)
    cards = []
    for _, product, reasons, eligible, eligibility_reason, matched, quantity_decision, variants, min_price in scored[:payload.max_products]:
        card_date = delivery_date if delivery_constraint else None
        card = _product_ai_card(
            product, db, card_date,
            " · ".join(reasons) if reasons else "Phù hợp với yêu cầu tìm hoa",
            variants=variants if strict_recommendations else None,
        )
        card = _apply_quantity_eligibility(card, quantity_requirement, quantity_decision)
        card = card.model_copy(update={"eligible_to_order": eligible,
                                       "eligibility_reason": eligibility_reason,
                                       "matched_constraints": matched})
        cards.append(card)
    if intent == "SHOP_SEARCH" and (ctx["city"] or ctx["district"]):
        cards = []

    if settings.commercial_live and strict_recommendations and ctx["requested_time_slot"]:
        return _commercial_time_reply(payload, db, ctx, cards, delivery_date)

    if cards or (intent == "SHOP_SEARCH" and shop_cards and (ctx["city"] or ctx["district"])):
        if intent == "SHOP_SEARCH" and (ctx["city"] or ctx["district"]):
            area_label = " / ".join(x for x in (ctx["city"], ctx["district"]) if x)
            reply = f"Mình tìm thấy {len(shop_cards)} shop đang hoạt động tại {area_label}. Bạn có thể chọn shop rồi xem các sản phẩm đang bán."
        elif ctx["followup_index"]:
            reply = f"Đây là mẫu số {ctx['followup_index']} trong nhóm vừa rồi. Mình đã giữ nguyên ngữ cảnh trước đó để bạn hỏi tiếp về giá, đánh giá, biến thể hoặc giao hàng."
        elif ctx["sort_preference"] == "price":
            reply = "Mình đã lọc lại đúng nhóm sản phẩm trước đó và xếp từ giá thấp đến cao để bạn dễ chọn."
        elif ctx["sort_preference"] == "reviews":
            reply = "Mình đã giữ nguyên nhóm sản phẩm trước đó và xếp theo số lượt đánh giá từ nhiều đến ít."
        elif ctx["sort_preference"] == "rating":
            reply = "Mình đã giữ nguyên nhóm sản phẩm trước đó và xếp theo điểm đánh giá từ cao xuống thấp."
        elif ctx["asks_reviews"]:
            reply = "Mình giữ nguyên nhóm sản phẩm trước đó và hiển thị điểm đánh giá cùng số lượt đánh giá để bạn dễ chọn."
        elif ctx["asks_delivery"]:
            reply = "Mình giữ nguyên nhóm sản phẩm trước đó và kiểm tra thông tin giao hàng theo ngày bạn hỏi."
        elif ctx["comparison"]:
            reply = "Mình sẽ đặt các mẫu cạnh nhau theo giá, đánh giá, số lượt đánh giá, biến thể và khả năng giao hàng. Bạn có thể hỏi tiếp về bất kỳ tiêu chí nào."
        elif ctx["city"] or ctx["district"]:
            area_label = " / ".join(x for x in (ctx["city"], ctx["district"]) if x)
            reply = f"Mình đã lọc theo khu vực {area_label}. Các mẫu bên dưới đến từ shop đang hoạt động tại khu vực này; bạn có thể hỏi tiếp về giá, đánh giá hoặc ngày giao."
        elif ctx["requested_date"]:
            available_count = sum(1 for p in cards if p.delivery_available)
            reply = f"Mình tìm thấy {len(cards)} mẫu. Với {ctx['date_label']}, có {available_count} mẫu có ít nhất một biến thể có thể giao. Mình đã thêm giá, đánh giá, số lượt đánh giá và lịch giao vào từng mẫu."
        else:
            reply = f"Mình tìm thấy {len(cards)} mẫu phù hợp. Mình đã bổ sung giá theo biến thể, đánh giá, số lượt đánh giá, tồn kho và thông tin giao hàng để bạn dễ so sánh."
        if quantity_requirement.status == "UNIT_UNCLEAR":
            reply += " Mình chưa thể xác nhận số lượng vì chưa rõ đơn vị; bạn vui lòng nói rõ số bông, số bó hoặc số sản phẩm."
        elif quantity_requirement.status == "CLEAR" and any(p.eligible_to_order is False for p in cards):
            reply += " Thẻ sản phẩm ghi rõ biến thể đã kiểm tra và lý do mẫu chưa đủ điều kiện; mình chưa tự đổi sang biến thể khác."
        elif quantity_requirement.status == "NOT_SPECIFIED":
            reply += " Chưa có số lượng cụ thể nên trạng thái đặt hàng của các mẫu chưa được xác minh."
        if any(p.eligibility_reason == "LOCATION_REQUIRED" for p in cards):
            reply += " Chưa thể xác nhận giao nhanh nếu chưa chọn địa chỉ giao có tọa độ."
    else:
        reply = "Mình chưa tìm thấy mẫu phù hợp. Bạn có thể cho mình biết loại hoa, màu, dịp tặng, ngân sách hoặc ngày muốn nhận."

    if settings.commercial_live and ctx["budget"] is not None and intent != "SHOP_SEARCH":
        reply = _commercial_budget_reply(ctx, cards) or reply
    if settings.commercial_live and ctx["budget"] is not None and not cards:
        suggestions = ["Bỏ giới hạn giá"]
    elif ctx["city"] or ctx["district"]:
        suggestions = ["So sánh các shop ở khu vực này", "Shop nào nhiều đánh giá hơn?", "Mẫu nào rẻ hơn?", "Shop nào giao nhanh hơn?"]
    elif ctx["requested_date"]:
        suggestions = ["So sánh các mẫu này", "Mẫu nào nhiều đánh giá hơn?", "Có mẫu nào giao hôm nay không?", "Cho tôi lựa chọn rẻ hơn"]
    elif ctx["budget"]:
        suggestions = ["So sánh các mẫu trong ngân sách", "Mẫu nào giao ngày mai?", "Mẫu nào nhiều đánh giá hơn?", "Tư vấn giúp tôi chọn theo dịp tặng"]
    else:
        suggestions = ["Hoa hồng đỏ dưới 500k", "So sánh các mẫu phù hợp", "Mẫu nào giao hôm nay?", "Tư vấn giúp tôi chọn theo dịp tặng"]
    if intent != "SHOP_SEARCH":
        reply = _assistant_material_reply(ctx, cards, reply)
    comparison = {"product_ids": [p.id for p in cards[:4]], "criteria": ["Giá", "Đánh giá", "Lượt đánh giá", "Biến thể", "Khả năng giao hàng"]} if ctx["comparison"] else None
    return AIChatOut(reply=reply, intent=intent if cards or intent == "SHOP_SEARCH" else "NO_MATCH", products=cards, shops=shop_cards if intent == "SHOP_SEARCH" and (ctx["city"] or ctx["district"]) else [], suggestions=suggestions, comparison=comparison)



def _commercial_time_reply(payload, db, ctx, cards, delivery_date):
    requested = ctx["requested_time_slot"]
    label = ctx["date_label"] or "hôm nay"
    if cards:
        return AIChatOut(
            intent="PRODUCT_SEARCH", products=cards,
            reply=f"Có {len(cards)} mẫu còn khung {requested} {label} theo lịch và tồn kho của shop. "
                  "Chọn địa chỉ ở bước thanh toán để kiểm tra tuyến và phí giao.",
        )

    # Keep the current budget, variants and referenced products when looking
    # for an earlier/later slot. This is a catalog and calendar check, not a booking.
    alternatives = _deterministic_chat(
        payload, db, strict_recommendations=True, context={**ctx, "requested_time_slot": None,
                                                           "requested_date": delivery_date, "date_label": label},
    )
    alternative_shops = {card.shop_id for card in alternatives.products}
    next_slot = None
    if alternative_shops:
        shops = db.scalars(select(Shop).where(Shop.id.in_(alternative_shops))).all()
        next_slot = next((slot for slot in DEFAULT_DELIVERY_SLOTS if slot > requested and any(
            _shop_slot_state(shop, delivery_date, slot, db, ctx["delivery_type"] or "STANDARD",
                             allow_bootstrap_defaults=True)[0] for shop in shops
        )), None)
    reply = f"Mình chưa tìm được mẫu đáp ứng các điều kiện và còn khung {requested} {label}."
    if next_slot:
        reply += f" Khung tiếp theo mình kiểm tra được là {next_slot}. Phí và tuyến giao cần xác nhận tại checkout."
        suggestions = [f"Kiểm tra giao lúc {int(next_slot[:2])}h {label}"]
    else:
        reply += " Bạn có thể đổi giờ hoặc ngày nhận để mình kiểm tra lại."
        suggestions = ["Bỏ khung giờ", "Mẫu nào giao ngày mai?"]
    return AIChatOut(intent="DELIVERY_CLARIFICATION", reply=reply, suggestions=suggestions)

def _commercial_budget_reply(ctx, cards):
    if (ctx["budget"] is None or ctx["sort_preference"] or ctx["comparison"] or ctx["followup_index"]
            or ctx["asks_reviews"] or ctx["asks_delivery"]):
        return None

    def vnd(amount):
        return f"{amount:,.0f}".replace(",", ".") + " ₫"

    flower = f"hoa {ctx['flower_type'].lower().removeprefix('hoa ')}" if ctx["flower_type"] else "hoa"
    amount = vnd(ctx["budget"])
    mode = ctx["budget_mode"]
    if mode == "range":
        constraint = f"từ {vnd(ctx['budget_min'])} đến {vnd(ctx['budget_max'])}"
    elif mode == "min":
        constraint = f"{'trên' if ctx['budget_strict_min'] else 'từ'} {amount}"
    elif mode == "max":
        constraint = f"tối đa {amount}"
    else:
        constraint = f"tầm {amount}"
    if ctx.get("budget_order_total"):
        if not cards:
            return (f"Mình chưa tìm được mẫu {flower} có tổng tiền hoa {constraint} cho số lượng yêu cầu. "
                    "Bạn có thể đổi số lượng hoặc ngân sách.")
        first = cards[0]
        selected = next((variant for variant in first.variants
                         if variant.get("id") == first.selected_variant_id), None)
        if selected is not None and first.selected_variant_order_quantity:
            quantity = first.selected_variant_order_quantity
            unit_price = Decimal(str(selected["price"]))
            total = budget_price(unit_price, quantity, order_total=True)
            return (f"Mẫu {first.name}: {quantity} × {vnd(unit_price)} = {vnd(total)} tiền hoa, "
                    "chưa gồm phí giao và ưu đãi. Kiểm tra tổng thanh toán tại bước thanh toán.")
        return "Mình chưa xác minh được tổng tiền hoa cho số lượng yêu cầu."
    if not cards:
        return (f"Mình chưa tìm được mẫu {flower} {constraint} đáp ứng các điều kiện hiện tại. "
                "Bạn có thể điều chỉnh mức giá hoặc bỏ giới hạn giá để xem thêm.")
    if mode == "target":
        if ctx["occasion"]:
            return None
        first = cards[0]
        prices = [Decimal(str(variant["price"])) for variant in first.variants]
        nearest = min(prices or [first.min_price], key=lambda price: abs(price - ctx["budget"]))
        difference = nearest - ctx["budget"]
        variation = (f", {'cao hơn' if difference > 0 else 'thấp hơn'} {vnd(abs(difference))} so với mức bạn hỏi"
                     if difference else "")
        primary = _primary_catalog_flower(first, ctx["flower_type"])
        kind = flower if primary else f"phối có {flower}"
        reply = f"Mẫu {kind} gần mức {amount} nhất là {first.name} với giá {vnd(nearest)}{variation}."
        if ctx["flower_type"] and primary:
            mixed = min((card for card in cards if not _primary_catalog_flower(card, ctx["flower_type"])
                         and card.min_price < nearest), key=lambda card: card.min_price, default=None)
            if mixed:
                reply += f" Nếu thích bó phối có {flower}, {mixed.name} có giá từ {vnd(mixed.min_price)}."
        return reply + " Chọn biến thể và ngày nhận để kiểm tra khả năng giao."
    return (f"Mình tìm thấy {len(cards)} mẫu {flower} có biến thể giá {constraint}. "
            "Chọn biến thể và ngày nhận để kiểm tra khả năng giao.")


@router.post("/ai/search", response_model=AIChatOut)
def ai_search(payload: AISearchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Semantic retrieval when configured; preserve the deterministic AI contract as fallback."""
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Customer role required")
    ctx = _parse_ai_context(payload.message, payload.conversation)
    result = _search_catalog(payload, user, db, ctx)
    if not ctx.get("budget_order_total"):
        result = academic_gemini.commercial_advice(result, ctx)
    if settings.commercial_live and result.products and db.get_bind().dialect.name == "postgresql":
        try:
            db.execute(text("INSERT INTO public.commercial_ai_advice (customer_id, gemini_used) VALUES (:id, :gemini)"),
                       {"id": user.id, "gemini": result.retrieval_mode == "gemini_catalog_advice"})
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.warning("Commercial advice attribution could not be recorded")
    return result


def _search_catalog(payload, user, db, ctx):
    if "y nghia" in ctx["current_norm"]:
        meaning = {
            "Hoa hồng": "Hoa hồng thường tượng trưng cho tình yêu và sự trân trọng.",
            "Tulip": "Tulip thường gợi sự thanh lịch và tình cảm chân thành.",
            "Hướng dương": "Hướng dương thường gợi sự lạc quan và niềm tin.",
            "Ly": "Hoa ly thường gợi sự trang trọng và thanh khiết.",
        }.get(ctx["flower_type"])
        return AIChatOut(intent="FLOWER_MEANING", reply=meaning or "Bạn muốn tìm hiểu ý nghĩa của loại hoa nào?")
    if "loi chuc" in ctx["current_norm"] or "viet thiep" in ctx["current_norm"]:
        event = {"Sinh nhật": "birthday", "Tốt nghiệp": "graduation", "Cưới": "wedding"}.get(ctx["occasion"])
        recipient = next((key for label, key in (
            ("me", "mother"), ("nguoi yeu", "partner"), ("dong nghiep", "colleague"), ("cho ban", "friend"),
        ) if re.search(r"\b" + label + r"\b", ctx["normalized"])), None)
        if "cam on" in ctx["current_norm"]:
            event = "thanks"
        draft = academic_gemini.academic_card(event, recipient)
        template = {
            "birthday": "Chúc bạn sinh nhật vui vẻ, luôn khỏe mạnh và gặp nhiều điều tốt đẹp!",
            "graduation": "Chúc mừng bạn tốt nghiệp! Chúc bạn tự tin và gặp nhiều niềm vui trên chặng đường mới.",
            "wedding": "Chúc hai bạn luôn yêu thương, đồng hành và xây dựng một mái ấm hạnh phúc.",
            "thanks": "Cảm ơn bạn vì đã quan tâm và đồng hành. Chúc bạn luôn vui và bình an!",
            "Giáng sinh": "Chúc bạn mùa Giáng sinh an lành, ấm áp và tràn ngập niềm vui bên những người thương yêu!",
            "Khai trương": "Chúc mừng khai trương hồng phát, buôn may bán đắt và vạn sự hanh thông!",
            "Kỷ niệm": "Chúc mừng ngày kỷ niệm thật nhiều yêu thương, gắn bó và những khoảnh khắc đáng nhớ!",
            "Tình yêu": "Gửi bạn những đóa hoa tươi thắm nhất cùng thật nhiều yêu thương và bình yên mỗi ngày.",
        }.get(event or ctx["occasion"], "Bạn muốn viết lời chúc cho dịp gì và gửi đến ai?")
        source = "openrouter" if settings.commercial_live and settings.ai_generation_provider == "openrouter_free" else "gemini"
        return AIChatOut(intent="CARD_MESSAGE", reply=draft or template,
                         retrieval_mode=(source + "_card") if draft else "deterministic_fallback",
                         ai_provider=source if draft else None,
                         ai_model=(settings.ai_openrouter_model if source == "openrouter" else academic_gemini.MODEL) if draft else None)
    chat_payload = AIChatMessageIn(message=payload.message, conversation=payload.conversation,
                                   max_products=payload.max_products)
    if ctx["delivery_deadline"] or ctx["unsupported_time"]:
        return _deterministic_chat(chat_payload, db)
    address = None
    if payload.address_id is not None:
        address = db.scalar(select(CustomerAddress).where(
            CustomerAddress.id == payload.address_id, CustomerAddress.customer_id == user.id))
        if not address:
            raise HTTPException(404, "Customer address not found")
    if _standalone_container_request(payload.message):
        return _standalone_container_reply()
    fallback = _deterministic_chat(chat_payload, db, strict_recommendations=True, context=ctx)
    if (fallback.intent in {"QUANTITY_CLARIFICATION", "FLOWER_CLARIFICATION"}
            or (settings.commercial_live and ctx["requested_time_slot"] and ctx["delivery_type"] not in {"FAST", "EXPRESS"})):
        return fallback
    if ctx["delivery_type"] == "EXPRESS" and (not address or address.latitude is None or address.longitude is None):
        return AIChatOut(intent="DELIVERY_CLARIFICATION",
                         reply="Cần địa chỉ giao có tọa độ để xác nhận Express.")
    if ctx["delivery_type"] == "FAST":
        return fallback
    suggestion = academic_gemini.academic_occasion(ctx) if fallback.products else None
    if suggestion:
        fallback = fallback.model_copy(update={"reply": fallback.reply + f" Bạn có thể cân nhắc dịp {suggestion.lower()}."})
    managed_embeddings = settings.academic_demo or settings.commercial_live
    provider = configured_embedding_provider() if not managed_embeddings or settings.ai_semantic_search_enabled else None
    if not provider:
        return fallback.model_copy(update={"retrieval_mode": "deterministic_fallback", "semantic_enabled": False})

    try:
        if managed_embeddings:
            query_text = academic_gemini.controlled_query(ctx)
            if not query_text:
                return fallback
            query_vector = getattr(provider, "academic_query", provider.embed_text)(query_text)
        else:
            query_text = sanitize_embedding_text(" ".join(
                [sanitize_embedding_text(str(item.get("content", ""))) for item in payload.conversation[-8:]
                 if item.get("role") == "user"] + [sanitize_embedding_text(payload.message)]
            ))
            query_vector = provider.embed_text(query_text)
        ranked_ids = semantic_candidate_ids(db, query_vector, provider.model_name,
                                             provider.version, settings.ai_embedding_candidate_limit)
        if not ranked_ids:
            return fallback.model_copy(update={"retrieval_mode": "deterministic_fallback", "semantic_enabled": False})
        minimum_similarity = settings.ai_embedding_min_cosine
        if minimum_similarity is not None:
            ranked_ids = [(id_, similarity) for id_, similarity in ranked_ids if similarity >= minimum_similarity]
            exact_lexical_match = (
                settings.ai_hybrid_retrieval and ctx["flower_type"] and ctx["color"]
                and fallback.products
            )
            if not ranked_ids and not exact_lexical_match:
                if settings.commercial_live and fallback.products:
                    return fallback
                return AIChatOut(intent="NO_MATCH", reply="Chưa tìm được mẫu đủ gần với yêu cầu. "
                                 "Bạn có thể nêu loại hoa, màu sắc hoặc dịp tặng để tìm lại.",
                                 retrieval_mode="semantic", semantic_enabled=True)
        ids = [product_id for product_id, _ in ranked_ids]
        similarities = dict(ranked_ids)
        lexical_ranks = ({card.id: rank for rank, card in enumerate(fallback.products, 1)}
                         if settings.ai_hybrid_retrieval else {})
        ids.extend(product_id for product_id in lexical_ranks if product_id not in similarities)
        products = db.scalars(select(Product).options(
            selectinload(Product.shop), selectinload(Product.category),
            selectinload(Product.variants), selectinload(Product.options),
        ).join(Shop).where(Product.id.in_(ids), Product.status == "ACTIVE", Shop.status == "ACTIVE")).all()
        by_id = {product.id: product for product in products}
        ordered = [by_id[product_id] for product_id in ids if product_id in by_id]
        if ctx["city"] or ctx["district"]:
            ordered = [
                product for product in ordered
                if product.shop and _shop_matches_area(product.shop, ctx["city"], ctx["district"])
            ]
        query_norm = _norm_text(ctx["context"])
        active_shops = db.scalars(select(Shop).where(Shop.status == "ACTIVE")).all()
        explicit_shop_ids = {shop.id for shop in active_shops if _norm_text(shop.name) and
                             _norm_text(shop.name) in query_norm}
        if explicit_shop_ids:
            ordered = [product for product in ordered if product.shop_id in explicit_shop_ids]
        allowed_ids = _ai_reference_filter(ctx)
        if allowed_ids is not None:
            ordered = [product for product in ordered if product.id in allowed_ids]

        ranked_cards = []
        quantity_requirement = ctx["quantity_requirement"]
        catalog_occasion = ctx.get("catalog_occasion")
        for product in ordered:
            if settings.academic_demo and academic_gemini.controlled_document(product) is None:
                continue
            if settings.commercial_live and academic_gemini.controlled_commercial_document(product) is None and product.id in similarities:
                continue
            variants = [variant for variant in product.variants if variant.is_active]
            quantity_decision = _quantity_eligibility(
                product, quantity_requirement, db, ctx["requested_date"],
            )
            variants = _eligible_ai_variants(variants, ctx, quantity_decision, db)
            if not variants:
                continue
            prices = [budget_price(variant.price, quantity_decision["order_quantity"], order_total=True)
                      if ctx.get("budget_order_total") else variant.price for variant in variants]
            document = product_embedding_document(product)
            hay = _norm_text(document)
            if not _matches_catalog_intent(product, ctx):
                continue
            flower_source = _norm_text(product.flower_type or product.name)
            if any(_matches_ai_flower_type(product, flower_source, kind) for kind in ctx["excluded_flowers"]):
                continue
            if ctx["flower_type"] and not _matches_ai_flower_type(product, flower_source, ctx["flower_type"]):
                continue
            color_source = _norm_text(product.color or product.name)
            if ctx["color"] and not re.search(r"(?<!\w)" + re.escape(_norm_text(ctx["color"])) + r"(?!\w)", color_source):
                continue
            if catalog_occasion and not _matches_ai_catalog_occasion(product, catalog_occasion):
                continue
            if not catalog_occasion and ctx["occasion"] and _norm_text(ctx["occasion"]) not in hay:
                continue
            requested_date = ctx["requested_date"]
            matched = []
            if ctx["budget"] is not None: matched.append("ngân sách")
            if ctx["city"]: matched.append("khu vực")
            if ctx["flower_type"]: matched.append("loại hoa")
            if ctx["color"]: matched.append("màu sắc")
            if ctx["occasion"]: matched.append("dịp tặng")
            if requested_date: matched.append("ngày giao và tồn/năng lực biến thể")
            if quantity_decision.get("selected_variant"):
                matched.append("số lượng và biến thể")
            eligible = quantity_decision["eligible_to_order"]
            eligibility_reason = quantity_decision["eligibility_reason"]
            delivery_constraint = bool(requested_date or ctx["requested_time_slot"] or ctx["delivery_type"])
            delivery_date = requested_date or _business_today()
            if delivery_constraint:
                delivery_failure = None
                if ctx["delivery_type"] == "EXPRESS":
                    if not address or address.latitude is None or address.longitude is None:
                        delivery_failure = ("LOCATION_REQUIRED", "Cần địa chỉ giao có tọa độ để xác nhận Express.")
                    elif not product.shop or product.shop.latitude is None or product.shop.longitude is None:
                        delivery_failure = ("LOCATION_UNAVAILABLE", "Shop chưa có tọa độ giao hàng.")
                    else:
                        max_radius = (product.shop.express_radius_km if product.shop.express_radius_km is not None
                                      else product.shop.delivery_radius_km)
                        distance = calculate_distance_km(float(product.shop.latitude), float(product.shop.longitude),
                                                         float(address.latitude), float(address.longitude))
                        express_ok, express_reason = express_eligibility(
                            distance, float(max_radius) if max_radius is not None else None,
                            enabled=product.shop.express_enabled)
                        if not express_ok:
                            delivery_failure = (express_reason or "EXPRESS_UNAVAILABLE", "Địa chỉ nhận hoặc shop chưa đáp ứng điều kiện giao nhanh.")
                if not delivery_failure and (ctx["requested_time_slot"] or requested_date or ctx["delivery_type"]):
                    slot = ctx["requested_time_slot"]
                    if slot:
                        slot_ok, _, _, slot_reason = _shop_slot_state(
                            product.shop, delivery_date, slot, db, ctx["delivery_type"] or "STANDARD")
                        if not slot_ok:
                            delivery_failure = (slot_reason.upper(), "Khung giờ giao được yêu cầu không còn khả dụng.")
                    else:
                        configured_slots = db.scalars(select(DeliverySlot).where(
                            DeliverySlot.shop_id == product.shop_id, DeliverySlot.is_active.is_(True))).all()
                        feasible = any(_shop_slot_state(product.shop, delivery_date, configured.time_slot, db,
                                                         ctx["delivery_type"] or "STANDARD")[0]
                                       for configured in configured_slots)
                        if not feasible:
                            delivery_failure = ("NO_DELIVERY_CAPACITY", "Shop không còn khung giờ/công suất phù hợp.")
                if delivery_failure:
                    continue
                eligible = True
                matched.append("khả năng giao, khung giờ và công suất shop")
            if quantity_requirement.status == "NOT_SPECIFIED" and not delivery_constraint:
                eligible = None

            similarity = similarities.get(product.id)
            reason = ("Phù hợp theo ý nghĩa yêu cầu và điều kiện marketplace" if similarity is not None
                      else "Khớp từ khóa và các điều kiện đã kiểm tra")
            card = _product_ai_card(product, db, delivery_date if delivery_constraint else None, reason, variants=variants)
            card = _apply_quantity_eligibility(card, quantity_requirement, quantity_decision)
            card = card.model_copy(update={
                "relevance_score": round(similarity, 6) if similarity is not None else None,
                "eligible_to_order": eligible,
                "eligibility_reason": eligibility_reason,
                "matched_constraints": matched,
            })
            # Semantic similarity leads; verified business fit and availability
            # provide small deterministic boosts without overriding hard filters.
            ranking_score = (similarity if similarity is not None else -1.0) + 0.02 * len(matched)
            if product.id in lexical_ranks:
                ranking_score += 0.10 / lexical_ranks[product.id]
            if ctx["budget"] is not None and ctx["budget_mode"] == "target":
                closest_price = min(abs(float(price) - float(ctx["budget"])) for price in prices)
                ranking_score += 0.02 * max(0.0, 1.0 - closest_price / max(float(ctx["budget"]), 1.0))
            if delivery_constraint and eligible:
                ranking_score += 0.03
            if product.review_count:
                ranking_score += min(float(product.rating or 0) / 5, 1) * 0.01
            ranked_cards.append((ranking_score, card))

        if not ranked_cards:
            if settings.commercial_live and (fallback.products or ctx["budget"] is not None or
                                             ctx["material"].required or ctx["material"].excluded):
                return fallback
            return AIChatOut(intent="NO_MATCH", reply="Chưa có sản phẩm đáp ứng các điều kiện đã kiểm tra.",
                             retrieval_mode="semantic", semantic_enabled=True)
        ranked_cards.sort(key=lambda item: item[0], reverse=True)
        commercial_price_sort = settings.commercial_live and ctx["sort_preference"] == "price"
        if commercial_price_sort:
            ranked_cards.sort(key=lambda item: (
                budget_price(item[1].min_price, item[1].selected_variant_order_quantity, order_total=True)
                if ctx.get("budget_order_total") else item[1].min_price
            ))
        elif (settings.commercial_live and ctx["budget"] is not None and ctx["budget_mode"] == "target"
                and not (ctx["sort_preference"] or ctx["occasion"])):
            ranked_cards.sort(key=lambda item: (
                not _primary_catalog_flower(item[1], ctx["flower_type"]),
                min(abs((budget_price(variant["price"], item[1].selected_variant_order_quantity, order_total=True)
                         if ctx.get("budget_order_total") else Decimal(str(variant["price"]))) - ctx["budget"])
                    for variant in item[1].variants),
            ))
        preferred_material = ctx["material"].preferred
        if preferred_material and not ctx["sort_preference"]:
            ranked_cards.sort(key=lambda item: item[1].material_type != preferred_material)
        cards = [card for _, card in ranked_cards[:payload.max_products]]
        if not any(card.relevance_score is not None for card in cards):
            return fallback.model_copy(update={"retrieval_mode": "deterministic_fallback", "semantic_enabled": False})
        reply = "Mình tìm thấy sản phẩm theo ý nghĩa yêu cầu và đã lọc bằng giá, trạng thái shop, biến thể và điều kiện giao hàng hiện có."
        if commercial_price_sort:
            reply = ("Mình đã xếp các mẫu phù hợp từ tổng tiền hoa thấp đến cao, chưa gồm phí giao và ưu đãi."
                     if ctx.get("budget_order_total") else "Mình đã xếp các mẫu phù hợp từ giá biến thể thấp đến cao.")
        if suggestion:
            reply += f" Bạn có thể cân nhắc dịp {suggestion.lower()}."
        if quantity_requirement.status == "UNIT_UNCLEAR":
            reply += " Mình chưa thể xác nhận số lượng vì chưa rõ đơn vị; bạn vui lòng nói rõ số bông, số bó hoặc số sản phẩm."
        elif quantity_requirement.status == "NOT_SPECIFIED":
            reply += " Chưa có số lượng cụ thể nên trạng thái đặt hàng của các mẫu chưa được xác minh."
        if settings.commercial_live:
            reply = _commercial_budget_reply(ctx, cards) or reply
        intent = "PRODUCT_SEARCH" if fallback.intent in {"NO_MATCH", "DELIVERY_CLARIFICATION"} else fallback.intent
        comparison = (fallback.comparison.model_copy(update={"product_ids": [card.id for card in cards[:4]]})
                      if fallback.comparison else None)
        return AIChatOut(reply=_assistant_material_reply(ctx, cards, reply), intent=intent, products=cards, shops=fallback.shops,
                         suggestions=fallback.suggestions, comparison=comparison,
                         retrieval_mode="semantic", semantic_enabled=True)
    except (EmbeddingProviderError, SQLAlchemyError, ValueError) as exc:
        db.rollback()
        logger.warning("Semantic retrieval unavailable; using deterministic fallback (%s)", type(exc).__name__)
        return fallback.model_copy(update={"retrieval_mode": "deterministic_fallback", "semantic_enabled": False})


@router.post("/admin/ai/product-embeddings/reindex")
def reindex_product_embeddings(limit: int = 100, offset: int = 0,
                               user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if limit < 1 or limit > 500 or offset < 0:
        raise HTTPException(422, "limit must be 1..500 and offset must be non-negative")
    if settings.commercial_live and limit > min(settings.ai_gemini_embedding_rpm, settings.ai_embedding_daily_limit):
        raise HTTPException(422, "Batch exceeds the commercial embedding request budget")
    provider = configured_embedding_provider()
    if not provider:
        raise HTTPException(503, "Embedding provider is not configured")
    catalog = select(Product).options(
        selectinload(Product.shop), selectinload(Product.category),
        selectinload(Product.variants), selectinload(Product.options),
    ).join(Shop).where(Product.status == "ACTIVE", Shop.status == "ACTIVE")
    if settings.academic_demo:
        catalog = catalog.where(Shop.code == academic_gemini.DEMO_SHOP,
                                Product.variants.any(and_(ProductVariant.is_active.is_(True),
                                                           ProductVariant.sku.in_(tuple(academic_gemini.DEMO_DOCUMENTS)))))
    products = db.scalars(catalog.order_by(Product.id).offset(offset).limit(limit)).all()
    indexed = unchanged = 0
    try:
        for product in products:
            if settings.academic_demo:
                document = academic_gemini.controlled_document(product)
            elif settings.commercial_live:
                document = academic_gemini.controlled_commercial_document(product)
            else:
                document = product_embedding_document(product)
            if not document:
                continue
            if upsert_product_embedding(db, product.id, document, provider):
                indexed += 1
            else:
                unchanged += 1
        db.commit()
    except (EmbeddingProviderError, SQLAlchemyError) as exc:
        db.rollback()
        raise HTTPException(502, f"Embedding indexing failed ({type(exc).__name__})")
    last_product_id = products[-1].id if products else None
    remaining = db.scalar(select(func.count()).select_from(
        catalog.where(Product.id > last_product_id).subquery()
    )) if last_product_id else 0
    return {"indexed": indexed, "unchanged": unchanged,
            "model": provider.model_name, "version": provider.version,
            "next_offset": offset + len(products),
            "remaining_after_batch": remaining or 0}


def _color_hit(color: str, hay: str, words: set[str]) -> bool:
    """Word-level colour match: 'do' must no longer match words like 'dong'."""
    for keyword in color_keywords(color):
        if " " in keyword:
            if keyword in hay:
                return True
        elif keyword in words:
            return True
    return False


def _local_visual_descriptor():
    from app.services import image_vector_store as store
    return {'model_id':store.MODEL_ID,'model_revision':store.MODEL_REVISION,
            'weights_sha256':store.WEIGHTS_SHA256,'preprocessing_version':store.PREPROCESSING_VERSION}


@router.get('/ai/capabilities')
def ai_capabilities():
    """Public static capabilities; no keys, account data or provider requests."""
    try:
        descriptor=_local_visual_descriptor()
    except ImportError:
        descriptor=None
    return {'local_visual_search':{'enabled':bool(settings.commercial_live and settings.ai_local_visual_search_enabled
                                                 and not settings.recovery_mode and descriptor),
                                  'descriptor':descriptor,'dimensions':768,'image_sent_to_provider':False,
                                  'download_required':True,'weights_bytes':63267466,
                                  'requires_active_customer':True,'species_recognition':False},
            'standalone_visual_search': {'enabled': _standalone_visual_search_enabled(),
                                         'requires_active_customer': (settings.live_standalone_image_search_available
                                                                      or settings.self_hosted_academic_image_search_available)},
            'external_vision':{'enabled':bool(settings.commercial_live and settings.commercial_vision_customer_uploads_enabled
                                              and settings.ai_gemini_vision_enabled and not settings.recovery_mode),
                               'requires_explicit_consent':True}}


def _local_visual_snapshot(rows,ctx,db):
    """Read availability/calendar once per request, preserving existing rules."""
    variants=[variant for product in rows for variant in product.variants if variant.is_active]
    today=_business_today()
    dates={ctx['requested_date'] or today}
    for variant in variants:
        days=(variant.minimum_preorder_days or 0,variant.preparation_time_days or 0)
        if all(type(value) is int and 0<=value<=3650 for value in days):
            dates.add(ctx['requested_date'] or today+timedelta(days=max(days)))
    variant_ids=[variant.id for variant in variants]
    shop_ids={product.shop_id for product in rows}
    snapshot={'batches':{variant.id:list(variant.inventory_batches) for variant in variants},
              'calendars':{},'closures':set(),'reservations':{},'express_reservations':{},'slots':{}}
    if variant_ids:
        snapshot['calendars']={(row.variant_id,row.available_date):row for row in db.scalars(select(AvailabilityCalendar).where(
            AvailabilityCalendar.variant_id.in_(variant_ids),AvailabilityCalendar.available_date.in_(dates)))}
    if shop_ids and (ctx['requested_date'] or ctx['requested_time_slot'] or ctx['delivery_type']):
        for row in db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id.in_(shop_ids))):
            snapshot['slots'].setdefault(row.shop_id,{})[row.time_slot]=row
        snapshot['closures']={(row.shop_id,row.date) for row in db.scalars(select(ShopDeliveryClosure).where(
            ShopDeliveryClosure.shop_id.in_(shop_ids),ShopDeliveryClosure.date.in_(dates)))}
        snapshot['reservations']={(shop,day,slot):count for shop,day,slot,count in db.execute(
            select(Delivery.shop_id,Delivery.delivery_date,Delivery.time_slot,func.count(Delivery.id)).where(
                Delivery.shop_id.in_(shop_ids),Delivery.delivery_date.in_(dates),Delivery.status.notin_(['CANCELLED','DELIVERED']))
            .group_by(Delivery.shop_id,Delivery.delivery_date,Delivery.time_slot))}
    return snapshot


def _local_visual_search(vector,ctx,db,image_sha256=None, *, filters=None):
    from app.services.image_domain_service import classify_image_domain
    domain=classify_image_domain(vector)
    if domain.status!='IN_DOMAIN':
        return AIChatOut(intent='NO_MATCH',retrieval_mode='local_image_domain',vision_status=domain.status,
            image_domain_status=domain.status,image_match_status=None,
            vision_reason=domain.reason,reply=('Ảnh này không thuộc nhóm hoa hoặc sản phẩm liên quan. Hãy chọn ảnh hoa rõ hơn.'
                if domain.status=='OUT_OF_DOMAIN' else 'Chưa đủ bằng chứng xác nhận ảnh thuộc nhóm hoa. Hãy gửi ảnh rõ hơn hoặc tìm bằng mô tả.'))
    from app.services.image_vector_store import match_image_candidates
    # Fold sales into the catalog read rather than issuing extra queries per
    # response/card. Schema discovery plus all existing eligibility reads retain
    # the established eight-query ceiling, independent of catalog size.
    sales=verified_sales_projection(db,by_variant=False)
    records=db.execute(select(Product,sales.c.sold_quantity,sales.c.uncertain).outerjoin(sales,sales.c.product_id==Product.id).options(selectinload(Product.shop),selectinload(Product.options),
        selectinload(Product.variants).selectinload(ProductVariant.inventory_batches)).join(Shop).where(
            Product.status=='ACTIVE',Shop.status=='ACTIVE').order_by(Product.id).limit(5001)).all()
    rows=[record[0] for record in records]
    if len(rows)>5000:
        raise HTTPException(503,'Danh mục tìm ảnh vượt giới hạn xử lý. Bạn có thể tìm bằng mô tả.')
    sales_values=SalesMap()
    for product,quantity,uncertain in records:
        if quantity:sales_values[product.id]=int(quantity)
        if uncertain:sales_values.uncertain.add(product.id)
    db.info['public_ai_sales']=sales_values
    db.info['public_ai_sales_ids']={product.id for product in rows}
    snapshot=_local_visual_snapshot(rows,ctx,db)
    eligible={}
    if filters:
        from app.services.catalog_search import matches as matches_text, parse_query
        terms, lower, upper = parse_query(filters.keyword)
        flower_terms = parse_query(filters.flower)[0]
        color_terms = parse_query('màu ' + filters.color)[0] if filters.color else ()
        upper = min(value for value in (upper, filters.max_price, 10**15) if value is not None)
    day=ctx['requested_date'] or _business_today()
    references=_ai_reference_filter(ctx)
    for product in rows:
        if filters:
            if filters.shop_id and product.shop_id != filters.shop_id:
                continue
            if not matches_text(terms, (product.name, product.description, product.flower_type, product.occasion,
                                   product.color, product.shop.name), flower=product.flower_type, color=product.color):
                continue
            if flower_terms and not matches_text(flower_terms, (product.flower_type,),
                                              flower=product.flower_type, color=product.color):
                continue
            if color_terms and not matches_text(color_terms, (product.color,),
                                             flower='', color=product.color):
                continue
        if not _matches_catalog_intent(product, ctx):
            continue
        if references is not None and product.id not in references:
            continue
        if not _shop_matches_area(product.shop,ctx['city'],ctx['district']):
            continue
        kind=_norm_text(product.flower_type or product.name)
        if ctx['flower_type'] and not _matches_ai_flower_type(product,kind,ctx['flower_type']):
            continue
        if any(_matches_ai_flower_type(product,kind,excluded) for excluded in ctx['excluded_flowers']):
            continue
        if ctx['color'] and not _color_hit(ctx['color'],_norm_text(product.color),set(_norm_text(product.color).split())):
            continue
        requirement=ctx['quantity_requirement']
        decision=_quantity_eligibility(product,requirement,db,ctx['requested_date'],availability_snapshot=snapshot)
        variants=_eligible_ai_variants([variant for variant in product.variants if variant.is_active],ctx,decision,db,
                                       availability_snapshot=snapshot)
        if filters:
            variants = [v for v in variants if (lower or 0) <= v.price <= upper
                        and (not filters.shipping_method or v.shipping_method == filters.shipping_method)
                        and (not ctx['requested_date'] or v.shipping_method == 'INTERNAL')]
        if not variants:
            continue
        if ctx['requested_date'] or ctx['requested_time_slot'] or ctx['delivery_type']:
            configuration=snapshot['slots'].get(product.shop_id,{})
            candidates=[ctx['requested_time_slot']] if ctx['requested_time_slot'] else [slot for slot,row in configuration.items() if row.is_active]
            if not any(_shop_slot_state(product.shop,day,slot,db,'STANDARD',configuration=configuration,snapshot=snapshot)[0]
                       for slot in candidates):
                continue
        eligible[product.id]=(product,variants,requirement,decision)
    try:
        visual_decision=match_image_candidates(db,vector,list(eligible),image_sha256=image_sha256,**_local_visual_descriptor(),limit=20 if filters else 6)
        matches=visual_decision.matches
    except (SQLAlchemyError,ValueError):
        raise HTTPException(503,'Chỉ mục tìm ảnh hiện chưa sẵn sàng. Bạn có thể tìm bằng mô tả.') from None
    cards=[]
    import math
    for product_id,score in matches:
        if product_id not in eligible or type(score) not in (float,int) or not math.isfinite(score):
            continue
        product,variants,requirement,decision=eligible[product_id]
        card=_product_ai_card(product,db,ctx['requested_date'],
            ('Dấu vân tay ảnh khớp ảnh catalog; hãy kiểm tra mô tả và ngày giao.' if visual_decision.status=='EXACT_MATCH' else
             'Ảnh tương đồng vượt ngưỡng đã kiểm thử; chưa xác nhận loài hoa từ ảnh.'),
            variants=variants,availability_snapshot=snapshot)
        card=_apply_quantity_eligibility(card,requirement,decision)
        card.relevance_score=max(-1.0,min(1.0,float(score)))
        cards.append(card)
    return AIChatOut(intent='VISUAL_SEARCH' if cards else 'NO_MATCH',retrieval_mode='local_image_similarity',
        reply=('Chỉ hiển thị mẫu ảnh đạt điều kiện đối chiếu. Mình chưa xác nhận loài hoa từ ảnh. '
               'Bạn có thể nêu loại hoa, màu hoặc ngân sách để lọc thêm.' if cards else
               'Chưa tìm thấy ảnh sản phẩm phù hợp với các điều kiện hiện tại. Bạn có thể nêu loại hoa hoặc tìm bằng mô tả.'),
        products=cards,visual_similarity=True,vision_status=visual_decision.status,
        image_domain_status='IN_DOMAIN',image_match_status=visual_decision.status,
        vision_reason=visual_decision.reason,
        vision_provider='browser_siglip2',vision_model=_local_visual_descriptor()['model_id'],
        suggestions=['So sánh các mẫu này','Mẫu nào rẻ hơn?','Có mẫu giao ngày mai không?'] if cards else [])


def _standalone_visual_search_enabled():
    return settings.live_standalone_image_search_available or settings.self_hosted_academic_image_search_available or (
        settings.commercial_live and settings.commercial_data_mode == 'TEST'
        and settings.ai_local_visual_search_enabled and settings.ai_standalone_image_search_enabled
        and not settings.recovery_mode and not settings.commercial_operational_guard_enabled
        and not settings.demo_read_only
    )


class CatalogImageSearchIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    local_embedding: list[Annotated[float, Field(strict=True)]] = Field(min_length=768, max_length=768, repr=False)
    local_model: dict[str, str] = Field(max_length=4)
    local_image_sha256: str = Field(pattern=r'^[0-9a-f]{64}$', repr=False)
    keyword: str = Field(default='', max_length=160)
    flower: str = Field(default='', max_length=60)
    color: str = Field(default='', max_length=40)
    shop_id: Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)] | None = None
    max_price: Annotated[int, Field(strict=True, gt=0, lt=10**15)] | None = None
    delivery_date: date | None = None
    shipping_method: Literal['INTERNAL', 'EXTERNAL'] | None = None


def _validate_visual_descriptor(vector, descriptor):
    import math
    if (not isinstance(vector,list) or len(vector)!=768
            or any(type(value) not in (float,int) or abs(value)>1.001 or not math.isfinite(value) for value in vector)
            or abs(math.hypot(*vector)-1)>1e-3 or descriptor!=_local_visual_descriptor()):
        raise ValueError


@router.post('/catalog/image-search', response_model=AIChatOut)
def catalog_image_search(payload: CatalogImageSearchIn, request: Request, db: Session = Depends(get_db)):
    """Catalog lookup accepting a local embedding only."""
    if not _standalone_visual_search_enabled():
        raise HTTPException(503, 'Tìm ảnh sản phẩm chưa khả dụng.')
    if settings.live_standalone_image_search_available or settings.self_hosted_academic_image_search_available:
        principal = current_user(request_token(request, None), db)
        if principal.role != 'CUSTOMER':
            raise HTTPException(403, 'Chỉ tài khoản Khách hàng được tìm ảnh sản phẩm.')
    try:
        _validate_visual_descriptor(payload.local_embedding, payload.local_model)
    except ValueError:
        raise HTTPException(422, 'Đặc trưng ảnh hoặc mô hình không hợp lệ.') from None
    if payload.delivery_date:
        today = _business_today()
        if not today <= payload.delivery_date <= today + timedelta(days=365):
            raise HTTPException(422, 'Chọn ngày giao trong vòng 365 ngày tới.')
        if payload.shipping_method == 'EXTERNAL':
            raise HTTPException(422, 'Bộ lọc ngày giao chỉ áp dụng cho giao nội thành.')
    ctx = _parse_ai_context('Tìm hoa tương tự ảnh này', [])
    ctx['requested_date'] = payload.delivery_date
    return _local_visual_search(payload.local_embedding, ctx, db, payload.local_image_sha256, filters=payload)


@router.post("/ai/image-search", response_model=AIChatOut)
async def ai_image_search(file: UploadFile | None = File(None), conversation: str | None = Form(None),
                          db: Session = Depends(get_db), request: Request = None,
                          consent: bool = Form(False), response: Response = None,
                          local_embedding: str | None = Form(None), local_model: str | None = Form(None),
                          local_image_sha256: str | None = Form(None)):
    """Consented commercial Vision, or the explicitly labeled legacy color mode."""
    local_mode=isinstance(local_embedding,str)
    raw = await file.read(MAX_IMAGE_BYTES + 1) if file is not None and not local_mode else b''
    customer_uploads = settings.commercial_live and settings.commercial_vision_customer_uploads_enabled
    principal = None
    if customer_uploads or local_mode:
        token = request.cookies.get(ACADEMIC_SESSION) if request is not None else None
        if not token:
            raise HTTPException(401, "Hãy đăng nhập tài khoản Khách hàng để phân tích ảnh.")
        principal = current_user(token, db)
        if principal.role != "CUSTOMER":
            raise HTTPException(403, "Chỉ tài khoản Khách hàng được phân tích ảnh.")
        if local_mode and (not settings.commercial_live or not settings.ai_local_visual_search_enabled or settings.recovery_mode):
            raise HTTPException(503,'Tìm ảnh cục bộ hiện chưa được mở. Bạn có thể tìm bằng mô tả.')
        if not local_mode and file is None:
            raise HTTPException(422,'Hãy chọn ảnh để phân tích.')
        insight = {"colors": []}
    else:
        try:
            from app.services.image_search_service import validate_search_image
            quality=validate_search_image(raw,file.content_type if file is not None else None)
            if quality['status']:
                return AIChatOut(intent='NO_MATCH',retrieval_mode='image_quality',vision_status=quality['status'],
                    vision_reason=quality['reason'],reply='Ảnh quá nhỏ hoặc chưa có đủ chi tiết. Hãy gửi ảnh rõ hơn.')
            insight = analyze_flower_palette(raw, file.content_type if file is not None else None)
        except ImageSearchError as exc:
            status_code = 413 if exc.code == "IMAGE_TOO_LARGE" else 400
            raise HTTPException(status_code, exc.message)

    if conversation and len(conversation) > 80_000:
        raise HTTPException(422, "Ngữ cảnh hội thoại quá dài.")
    try:
        image_conversation = json.loads(conversation) if conversation else []
    except json.JSONDecodeError:
        raise HTTPException(400, "Conversation context không hợp lệ.")
    if (not isinstance(image_conversation, list) or len(image_conversation) > 40
            or any(not isinstance(turn, dict) for turn in image_conversation)):
        raise HTTPException(422, "Conversation context tối đa 40 tin nhắn.")
    image_ctx = _parse_ai_context("Tìm hoa tương tự ảnh này", image_conversation)
    if image_ctx["delivery_deadline"] or image_ctx["unsupported_time"] or image_ctx["delivery_type"] in {"FAST", "EXPRESS"}:
        return AIChatOut(intent="DELIVERY_CLARIFICATION",
                         reply="Hãy nhắn ngày và khung giờ giao cụ thể để mình kiểm tra lịch cửa hàng.")
    if local_mode:
        if len(local_embedding)>32_768 or not isinstance(local_model,str) or len(local_model)>2048:
            raise HTTPException(422,'Vector hoặc thông tin model không hợp lệ.')
        try:
            vector=json.loads(local_embedding)
            _validate_visual_descriptor(vector, json.loads(local_model))
        except (ValueError,TypeError,RecursionError):
            raise HTTPException(422,'Vector phải gồm 768 giá trị hữu hạn đã chuẩn hóa từ đúng model được công bố.') from None
        if local_image_sha256 is not None and not re.fullmatch('[0-9a-f]{64}',local_image_sha256):
            raise HTTPException(422,'Dấu vân tay ảnh không hợp lệ.')
        return await run_in_threadpool(_local_visual_search,vector,image_ctx,db,local_image_sha256)
    vision = None
    vision_meta = {}
    if customer_uploads:
        analysis = await run_in_threadpool(commercial_vision.analyze_customer_image, raw, file.content_type,
                                          customer_id=principal.id, consent=consent is True)
        vision_meta = {"vision_status": analysis.status, "vision_reason": analysis.reason,
                       "vision_attributes": analysis.attributes.model_dump() if analysis.attributes else None,
                       "vision_provider": analysis.provider,
                       "vision_model": analysis.model,
                       "retry_after_seconds": analysis.retry_after_seconds}
        if analysis.status != "recognized":
            if response is not None:
                response.status_code = analysis.http_status
                if analysis.retry_after_seconds:
                    response.headers["Retry-After"] = str(analysis.retry_after_seconds)
            message = {
                "consent_required": "Bạn cần đồng ý gửi ảnh đến dịch vụ AI được thông báo để nhận diện. Ảnh không được lưu vào hệ thống.",
                "no_flowers": "Ảnh này chưa có hoa được xác nhận. Hãy chọn ảnh hoa rõ hơn hoặc tìm bằng mô tả.",
                "image_unclear": "Ảnh chưa đủ rõ để xác định hoa đáng tin cậy. Hãy chụp gần và rõ phần bông hoa.",
                "species_uncertain": "Mình chưa đủ chắc chắn về loại hoa. Bạn có thể cho biết tên hoa hoặc gửi ảnh rõ hơn.",
                "vision_quota": "Đã đạt giới hạn phân tích ảnh. Bạn có thể tìm bằng mô tả và thử lại sau.",
                "provider_quota": "Dịch vụ nhận diện đang giới hạn lượt dùng. Bạn có thể tìm bằng mô tả và thử lại sau.",
                "generation_busy": "Dịch vụ nhận diện đang bận. Bạn có thể tìm bằng mô tả và thử lại sau.",
                "image_too_large": "Ảnh quá lớn. Hãy chọn ảnh dưới 8MB.",
                "invalid_image": "Hãy chọn ảnh JPEG, PNG hoặc WebP tĩnh và hợp lệ.",
                "invalid_media_type": "Hãy chọn ảnh JPEG, PNG hoặc WebP tĩnh và hợp lệ.",
                "empty_image": "Ảnh đang trống. Hãy chọn một ảnh khác.",
            }.get(analysis.reason, "Dịch vụ nhận diện hiện chưa sẵn sàng. Bạn có thể tìm hoa bằng mô tả.")
            vision_meta['vision_status']=('OUT_OF_DOMAIN' if analysis.reason=='no_flowers' else 'LOW_QUALITY_IMAGE' if analysis.reason=='image_unclear' else analysis.status)
            return AIChatOut(intent="NO_MATCH" if analysis.status == "rejected" else "VISION_UNAVAILABLE",
                             reply=message, retrieval_mode="vision_unavailable", **vision_meta)
        vision = analysis.attributes
    elif request is not None and settings.protected_storefront and settings.ai_gemini_vision_enabled:
        token = request.cookies.get(ACADEMIC_SESSION)
        if token:
            try:
                principal = current_user(token, db)
            except HTTPException:
                principal = None
            if principal is not None and principal.role == "CUSTOMER":
                if settings.commercial_live:
                    vision = await run_in_threadpool(academic_gemini.approved_commercial_vision, raw, file.content_type, principal.id)
                else:
                    vision = await run_in_threadpool(academic_gemini.approved_vision, raw, file.content_type)
    if vision is not None and vision.flowers_present != "yes":
        return AIChatOut(intent="NO_MATCH", retrieval_mode="gemini_vision_attributes",
                         reply="Gemini chưa xác nhận được hoa từ ảnh mẫu này. Bạn có thể tìm theo mô tả.")
    if vision is None:
        return AIChatOut(intent='NO_MATCH',retrieval_mode='image_domain_unavailable',vision_status='AMBIGUOUS',
            vision_reason='domain_classifier_unavailable',reply='Chưa đủ bằng chứng xác nhận ảnh thuộc nhóm hoa. Hãy dùng tìm kiếm ảnh cục bộ đã xác minh hoặc mô tả loại hoa.')
    palette = insight["colors"]
    tone = " / ".join(color.lower() for color in palette)
    if vision is None and not palette:
        return AIChatOut(intent="NO_MATCH", retrieval_mode="color_fallback",
                         reply="Mình chưa tách được tông màu ảnh. Bạn có thể nhập loại hoa hoặc màu muốn tìm.")
    stmt = select(Product).options(selectinload(Product.shop), selectinload(Product.variants), selectinload(Product.options)).join(Shop).where(Product.status == "ACTIVE", Shop.status == "ACTIVE")
    rows = db.scalars(stmt).all()
    scored = []
    vision_products = {}
    day = image_ctx["requested_date"] or _business_today()
    for product in rows:
        if not _matches_catalog_intent(product, image_ctx):
            continue
        if not _shop_matches_area(product.shop, image_ctx["city"], image_ctx["district"]):
            continue
        kind = _norm_text(product.flower_type or product.name)
        if image_ctx["flower_type"] and not _matches_ai_flower_type(product, kind, image_ctx["flower_type"]):
            continue
        if any(_matches_ai_flower_type(product, kind, excluded) for excluded in image_ctx["excluded_flowers"]):
            continue
        color = _norm_text(product.color)
        if image_ctx["color"] and _norm_text(image_ctx["color"]) not in color.split():
            continue
        matches = [index for index, label in enumerate(palette) if _color_hit(label, color, set(color.split()))]
        if vision is None and not matches:
            continue
        requirement = image_ctx["quantity_requirement"]
        decision = _quantity_eligibility(product, requirement, db, image_ctx["requested_date"])
        variants = _eligible_ai_variants([v for v in product.variants if v.is_active], image_ctx, decision, db)
        if not variants:
            continue
        if image_ctx["requested_date"] or image_ctx["requested_time_slot"] or image_ctx["delivery_type"]:
            slot = image_ctx["requested_time_slot"]
            slots = [slot] if slot else db.scalars(select(DeliverySlot.time_slot).where(
                DeliverySlot.shop_id == product.shop_id, DeliverySlot.is_active.is_(True),
            )).all()
            if not any(_shop_slot_state(product.shop, day, candidate, db, "STANDARD")[0] for candidate in slots):
                continue
        if vision is not None:
            card = _product_ai_card(product, db, image_ctx["requested_date"], "Khớp loại hoa từ thuộc tính ảnh",
                                    variants=variants)
            vision_products[product.id] = (product, _apply_quantity_eligibility(card, requirement, decision))
        else:
            index = matches[0]
            card = _product_ai_card(product, db, image_ctx["requested_date"], f"Tông {palette[index].lower()} tương đồng",
                                    variants=variants)
            scored.append((index, -_review_score(product), _apply_quantity_eligibility(card, requirement, decision)))
    if vision is not None:
        matches = rank_vision_matches(vision, (entry[0] for entry in vision_products.values()), limit=6)
        ids = [match.product_id for match in matches]
        for match in matches:
            vision_products[match.product_id][1].recommendation_reason = match.explanation
        if customer_uploads and not ids:
            vision_meta["vision_reason"] = "no_eligible_catalog_match"
        return AIChatOut(intent="VISUAL_SEARCH" if ids else "NO_MATCH",
                         retrieval_mode=("openrouter_vision_attributes" if vision_meta.get("vision_provider") == "openrouter"
                                         else "gemini_vision_attributes"),
                         reply=describe_vision(vision, "OpenRouter" if vision_meta.get("vision_provider") == "openrouter" else "Gemini") + (
                             " Các sản phẩm đã được đối chiếu với catalog." if ids
                             else " Chưa có sản phẩm phù hợp với thuộc tính nhận diện và bộ lọc của bạn."
                         ),
                         products=[vision_products[id_][1] for id_ in ids],
                         suggestions=["So sánh các mẫu này", "Mẫu nào rẻ hơn?", "Có mẫu giao ngày mai không?"],
                         **vision_meta)
    scored.sort(key=lambda row: row[:2])
    cards = [card for _, _, card in scored[:6]]
    reply = (f"Mình ước lượng tông màu ảnh là {tone}. Các mẫu bên dưới khớp tông và điều kiện đã kiểm tra."
             if cards else f"Mình ước lượng tông màu ảnh là {tone}, chưa có sản phẩm đáp ứng các điều kiện đã kiểm tra.")
    return AIChatOut(
        reply=reply,
        intent="VISUAL_SEARCH" if cards else "NO_MATCH",
        retrieval_mode="color_fallback",
        products=cards,
        suggestions=["So sánh các mẫu này", "Mẫu nào rẻ hơn?", "Mẫu nào nhiều đánh giá hơn?", "Có mẫu giao ngày mai không?"]
    )


def _conversation_access(conversation_id: int, user: User, db: Session):
    if user.role not in {"CUSTOMER", "SELLER"}:
        raise HTTPException(403, "Only conversation participants have access")
    conv = db.scalar(select(Conversation).options(selectinload(Conversation.customer), selectinload(Conversation.shop)).where(Conversation.id == conversation_id))
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if user.role == "CUSTOMER":
        allowed = conv.customer_id == user.id
    else:
        seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
        allowed = bool(seller and conv.shop.seller_id == seller.id)
    if not allowed:
        raise HTTPException(403, "You do not have access to this conversation")
    return conv

def _validate_conversation_content(db: Session, conv: Conversation, user: User, content: str) -> None:
    if not product_chat_policy.normalize(content):
        raise HTTPException(400, {"code": "CHAT_EMPTY_MESSAGE", "message": "Tin nhắn không được để trống."})
    if not product_chat_policy.violates(content):
        # Serialize the history check and the following insert for all product
        # chat writes. PostgreSQL READ COMMITTED sees the prior sender's commit
        # when the bounded history query runs after this lock succeeds.
        _acquire_sqlite_write_lock(db, "Đang gửi tin nhắn. Vui lòng thử lại.")
        db.execute(select(Conversation.id).where(Conversation.id == conv.id).with_for_update())
        recent = db.scalars(select(func.substr(Message.content, 1, 4000)).where(
            Message.conversation_id == conv.id,
            Message.sender_id == user.id,
            Message.message_type.in_(("TEXT", "PRODUCT", "QUOTE")),
            Message.created_at >= _legacy_utc_now() - timedelta(minutes=2),
        ).order_by(Message.id.desc()).limit(10)).all()
        if not product_chat_policy.violates_with_history(content, recent):
            return
    raise HTTPException(400, {"code": "CHAT_OFF_PLATFORM", "message": product_chat_policy.POLICY_MESSAGE})


def _conversation_out(conv: Conversation, user: User, db: Session):
    last = db.scalar(select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at.desc(), Message.id.desc()))
    from sqlalchemy import func as sa_func
    unread = db.scalar(select(sa_func.count(Message.id)).where(Message.conversation_id == conv.id, Message.sender_id != user.id, Message.read_at.is_(None))) or 0
    return ConversationOut(
        id=conv.id, customer_id=conv.customer_id, customer_name=conv.customer.full_name if conv.customer else "Khách hàng",
        shop_id=conv.shop_id, shop_name=conv.shop.name if conv.shop else "Flower Shop",
        shop_city=None, shop_district=None,
        last_message=last.content if last else None, last_message_at=last.created_at if last else conv.last_message_at, unread_count=int(unread)
    )

@router.get("/conversations", response_model=list[ConversationOut])
def conversations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Conversation).options(selectinload(Conversation.customer), selectinload(Conversation.shop)).order_by(Conversation.last_message_at.desc(), Conversation.id.desc())
    if user.role == "CUSTOMER":
        stmt = stmt.where(Conversation.customer_id == user.id)
    elif user.role == "SELLER":
        seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
        if not seller: return []
        stmt = stmt.join(Shop, Conversation.shop_id == Shop.id).where(Shop.seller_id == seller.id)
    else:
        raise HTTPException(403, "Only conversation participants have access")
    rows = db.scalars(stmt).all()
    return [_conversation_out(x, user, db) for x in rows]

@router.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(payload: ConversationCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Only customers can start a new conversation")
    shop = db.get(Shop, payload.shop_id)
    if not shop or shop.status != "ACTIVE":
        raise HTTPException(404, "Shop not found")
    conv = db.scalar(select(Conversation).where(Conversation.customer_id == user.id, Conversation.shop_id == shop.id))
    if not conv:
        conv = Conversation(customer_id=user.id, shop_id=shop.id)
        db.add(conv); db.commit(); db.refresh(conv)
    conv = db.scalar(select(Conversation).options(selectinload(Conversation.customer), selectinload(Conversation.shop)).where(Conversation.id == conv.id))
    return _conversation_out(conv, user, db)

def _product_for_conversation(conversation_id: int, user: User, product_id: int, variant_id: int, option_ids: list[int], db: Session):
    conv = _conversation_access(conversation_id, user, db)
    product = db.scalar(select(Product).options(selectinload(Product.shop), selectinload(Product.variants), selectinload(Product.options)).where(Product.id == product_id))
    variant = db.get(ProductVariant, variant_id)
    if not product or not variant or variant.product_id != product.id or product.shop_id != conv.shop_id:
        raise HTTPException(400, "Sản phẩm/biến thể không thuộc shop của cuộc trò chuyện hoặc đã ngừng bán")
    try:
        validate_commerce_status(product.shop, product, variant)
    except DeliveryValidationError as exc:
        raise HTTPException(409, exc.message)
    valid_options = db.scalars(select(ProductOption).where(ProductOption.product_id == product.id, ProductOption.id.in_(option_ids or [-1]))).all() if option_ids else []
    if len(valid_options) != len(set(option_ids or [])):
        raise HTTPException(400, "Có phụ kiện không hợp lệ cho sản phẩm này")
    return conv, product, variant, valid_options

def _sender_display_name(sender: User | None, shop_name: str | None = None) -> str | None:
    """Privacy: sellers never expose their personal name in chat.

    Customers keep their own name; sellers always appear as their shop so a
    buyer cannot see the real person behind the storefront.
    """
    if sender is None:
        return None
    if sender.role == "SELLER":
        return shop_name or "Shop"
    return sender.full_name


def _message_out(m: Message, db: Session, conv: Conversation | None = None):
    opts = db.scalars(select(ProductOption).where(ProductOption.product_id == m.product_id, ProductOption.id.in_(m.option_ids or [-1]))).all() if m.product_id and m.option_ids else []
    if conv is None:
        conv = db.scalar(select(Conversation).options(selectinload(Conversation.shop)).where(Conversation.id == m.conversation_id))
    shop_name = conv.shop.name if conv and conv.shop else None
    product_img = None
    if m.product:
        product_img = m.product.image_url or (m.product.image_urls[0] if m.product.image_urls else None)
    elif m.product_id:
        prod = db.get(Product, m.product_id)
        if prod:
            product_img = prod.image_url or (prod.image_urls[0] if prod.image_urls else None)
    return MessageOut(
        id=m.id, conversation_id=m.conversation_id, sender_id=m.sender_id,
        sender_name=_sender_display_name(m.sender, shop_name),
        sender_role=m.sender.role if m.sender else None, content=m.content,
        message_type=m.message_type, product_id=m.product_id, variant_id=m.variant_id,
        product_name=m.product.name if m.product else None, variant_name=m.variant.name if m.variant else None,
        product_image=product_img,
        quantity=m.quantity, option_ids=m.option_ids or [],
        option_summary=", ".join(o.name for o in opts) or None,
        unit_price=m.unit_price, quote_status=m.quote_status, quote_note=m.quote_note if m.message_type == "QUOTE" else None,
        created_at=m.created_at, read_at=m.read_at
    )

@router.post("/conversations/{conversation_id}/product", response_model=MessageOut, status_code=201)
def share_product_in_conversation(conversation_id: int, payload: ProductMessageIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv, product, variant, opts = _product_for_conversation(conversation_id, user, payload.product_id, payload.variant_id, payload.option_ids, db)
    if payload.note:
        _validate_conversation_content(db, conv, user, payload.note)
    option_total = sum((o.price for o in opts), Decimal("0"))
    msg = Message(conversation_id=conv.id, sender_id=user.id, created_at=_legacy_utc_now(), content=payload.note or "Gửi mẫu sản phẩm để trao đổi.", message_type="PRODUCT", product_id=product.id, variant_id=variant.id, quantity=payload.quantity, option_ids=sorted(set(payload.option_ids or [])), unit_price=variant.price + option_total)
    conv.last_message_at = _legacy_utc_now(); db.add(msg); db.commit(); db.refresh(msg)
    msg.sender = user; msg.product = product; msg.variant = variant
    return _message_out(msg, db, conv)

@router.post("/conversations/{conversation_id}/quote", response_model=MessageOut, status_code=201)
def create_product_quote(conversation_id: int, payload: QuoteCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER":
        raise HTTPException(403, "Chỉ shop mới có thể gửi báo giá")
    conv, product, variant, opts = _product_for_conversation(conversation_id, user, payload.product_id, payload.variant_id, payload.option_ids, db)
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller or product.shop.seller_id != seller.id:
        raise HTTPException(403, "Bạn không có quyền báo giá cho sản phẩm của shop này")
    if payload.unit_price < sum((o.price for o in opts), Decimal(0)):
        raise HTTPException(422, "Giá báo phải bao gồm toàn bộ phụ kiện đã chọn")
    if payload.unit_price * payload.quantity > _ORDER_AMOUNT_MAX:
        raise HTTPException(422, "Thành tiền báo giá vượt giới hạn đơn hàng")
    if variant.availability_type in {"IN_STOCK","SAME_DAY"} and payload.quantity > sellable_stock(variant, _business_today()):
        raise HTTPException(409, "Số lượng vượt quá tồn kho hiện có")
    if payload.note:
        _validate_conversation_content(db, conv, user, payload.note)
    msg = Message(conversation_id=conv.id, sender_id=user.id, created_at=_legacy_utc_now(), content=payload.note or "Shop gửi báo giá cho mẫu này.", message_type="QUOTE", product_id=product.id, variant_id=variant.id, quantity=payload.quantity, option_ids=sorted(set(payload.option_ids or [])), unit_price=payload.unit_price, quote_status="PENDING", quote_note=payload.note)
    conv.last_message_at = _legacy_utc_now(); db.add(msg); db.commit(); db.refresh(msg)
    msg.sender = user; msg.product = product; msg.variant = variant
    return _message_out(msg, db, conv)

@router.post("/conversations/{conversation_id}/messages/{message_id}/accept-quote")
def accept_quote(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER": raise HTTPException(403, "Chỉ khách hàng mới có thể xác nhận báo giá")
    _lock_cart_writer(db, user.id)
    conv = _conversation_access(conversation_id, user, db)
    msg = db.scalar(select(Message).where(
        Message.id == message_id, Message.conversation_id == conv.id,
    ).with_for_update())
    if not msg or msg.message_type != "QUOTE":
        raise HTTPException(404, "Báo giá không tồn tại")
    result = {"message": "Đã xác nhận báo giá và thêm sản phẩm vào giỏ.", "quote_message_id": msg.id}
    if msg.quote_status == "ACCEPTED":
        receipt = db.scalar(select(Message.quote_note).where(
            Message.conversation_id == conv.id, Message.sender_id == user.id,
            Message.message_type == "SYSTEM", Message.quote_note.like(f"quote-cart:%:{msg.id}"),
        ))
        cart_id = int(receipt.split(":")[1]) if receipt else None
        item = db.get(CartItem, cart_id) if cart_id is not None else None
        if not item or item.cart.user_id != user.id or item.product_id != msg.product_id or item.variant_id != msg.variant_id or sorted(item.option_ids or []) != sorted(msg.option_ids or []):
            raise HTTPException(409, "Báo giá đã được xử lý và dòng hàng không còn trong giỏ")
        return {**result, "cart_item_id": item.id}
    if msg.quote_status != "PENDING" or msg.unit_price is None or not msg.quantity or msg.quantity > 99:
        raise HTTPException(409, "Báo giá không còn hợp lệ")
    _, product, variant, opts = _product_for_conversation(
        conversation_id, user, msg.product_id, msg.variant_id, msg.option_ids, db,
    )
    custom_base = msg.unit_price - sum((o.price for o in opts), Decimal(0))
    if custom_base < 0 or (settings.commercial_live and not commercial_money.is_whole(msg.unit_price)):
        raise HTTPException(409, "Giá báo không còn hợp lệ. Vui lòng yêu cầu shop báo lại.")
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if not cart:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.flush()
    items = db.scalars(select(CartItem).where(
        CartItem.cart_id == cart.id, CartItem.product_id == product.id, CartItem.variant_id == variant.id,
    )).all()
    option_ids = sorted(set(msg.option_ids or []))
    item = next((row for row in items if sorted(row.option_ids or []) == option_ids
                 and row.custom_unit_price == custom_base
                 and _accepted_quote_price(db, row) in (None, msg.unit_price)), None)
    quantity = (item.quantity if item else 0) + msg.quantity
    if quantity > CART_INTEGER_MAX or msg.unit_price * quantity > _ORDER_AMOUNT_MAX:
        raise HTTPException(409, "Tổng số lượng hoặc thành tiền vượt giới hạn giỏ hàng")
    if variant.availability_type in {"IN_STOCK","SAME_DAY"} and quantity > sellable_stock(variant, _business_today()):
        raise HTTPException(409, "Số lượng vượt quá tồn kho hiện có")
    if not item:
        item = CartItem(cart_id=cart.id, product_id=product.id, variant_id=variant.id,
                        option_ids=option_ids, custom_unit_price=custom_base)
        db.add(item)
    item.quantity = quantity
    db.flush()
    cart_item_id = item.id
    msg.quote_status = "ACCEPTED"
    conv.last_message_at = _legacy_utc_now()
    # Keep the cart receipt and all-in price in the existing system message.
    db.add(Message(
        conversation_id=conv.id, sender_id=user.id, message_type="SYSTEM", product_id=product.id,
        variant_id=variant.id, quantity=msg.quantity, option_ids=option_ids, unit_price=msg.unit_price,
        quote_note=f"quote-cart:{cart_item_id}:{msg.id}",
        content="Tôi đã xác nhận báo giá và thêm sản phẩm vào giỏ để thanh toán trên AI FLOWER.",
    ))
    db.commit()
    return {**result, "cart_item_id": cart_item_id}


def _accepted_quote_price(db, item):
    if item.custom_unit_price is None:
        return None
    return db.scalar(select(Message.unit_price).where(
        Message.sender_id == item.cart.user_id, Message.message_type == "SYSTEM",
        Message.quote_note.like(f"quote-cart:{item.id}:%"),
        Message.product_id == item.product_id, Message.variant_id == item.variant_id,
    ).order_by(Message.id.desc()).limit(1))

@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def conversation_messages(conversation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conversation_access(conversation_id, user, db)
    rows = db.scalars(select(Message).options(selectinload(Message.sender), selectinload(Message.product), selectinload(Message.variant)).where(Message.conversation_id == conv.id).order_by(Message.created_at.asc(), Message.id.asc())).all()
    return [_message_out(m, db, conv) for m in rows]

@router.post("/conversations/{conversation_id}/messages", response_model=MessageOut, status_code=201)
def send_conversation_message(conversation_id: int, payload: MessageCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conversation_access(conversation_id, user, db)
    content = payload.content.strip()
    _validate_conversation_content(db, conv, user, content)
    msg = Message(conversation_id=conv.id, sender_id=user.id, content=content, created_at=_legacy_utc_now())
    conv.last_message_at = _legacy_utc_now()
    db.add(msg); db.commit(); db.refresh(msg)
    db.refresh(conv)
    # Reuse the masked serializer so a seller reply never reveals a personal name.
    msg.sender = user
    return _message_out(msg, db, conv)

@router.post("/conversations/{conversation_id}/read")
def mark_conversation_read(conversation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _conversation_access(conversation_id, user, db)
    now = _legacy_utc_now()
    rows = db.scalars(select(Message).where(Message.conversation_id == conv.id, Message.sender_id != user.id, Message.read_at.is_(None))).all()
    for msg in rows: msg.read_at = now
    db.commit()
    return {"marked": len(rows)}

@router.get("/products/{product_id}", response_model=ProductOut)
def product(product_id: int, db: Session = Depends(get_db)):
    obj = db.scalar(select(Product).join(Shop).options(selectinload(Product.variants).selectinload(ProductVariant.inventory_batches), selectinload(Product.options), selectinload(Product.shop)).where(Product.id == product_id, Product.status == "ACTIVE", Shop.status == "ACTIVE"))
    if not obj: raise HTTPException(404, "Product not found")
    return _with_canonical_product_images(_public_catalog_products(db, [obj])[0])

def _require_public_review_product(db: Session, product_id: int) -> None:
    visible = db.scalar(select(Product.id).join(Shop).where(
        Product.id == product_id, Product.status == "ACTIVE", Shop.status == "ACTIVE",
    ))
    if visible is None:
        raise HTTPException(404, "Không tìm thấy sản phẩm")


@router.get("/products/{product_id}/reviews", response_model=list[ReviewOut])
def product_reviews(product_id: int, db: Session = Depends(get_db)):
    _require_public_review_product(db, product_id)
    return [ReviewOut.model_validate(review).model_copy(update={"customer_name": review.customer.full_name})
            for review in review_service.valid_reviews(db, product_id)]

@router.get("/products/{product_id}/reviews/summary")
def product_review_summary(product_id: int, db: Session = Depends(get_db)):
    _require_public_review_product(db, product_id)
    reviews = review_service.valid_reviews(db, product_id)
    average = float(review_service.average_rating(reviews)) if reviews else None
    return {
        "review_count": len(reviews),
        "average_rating": average,
        "summary": f"Tổng hợp {len(reviews)} đánh giá đã xác minh." if reviews else None,
        "highlights": [],
        "improvements": [],
    }


@router.post("/seller/ai/product-copy", response_model=ProductAICopyOut)
def seller_ai_product_copy(payload: ProductAICopyIn, user: User = Depends(current_user)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    flower_type = payload.flower_type or "hoa tươi"
    color = payload.color or "màu sắc hài hòa"
    occasion = payload.occasion or "nhiều dịp đặc biệt"
    variants = ", ".join(payload.variant_names[:4]) or "nhiều lựa chọn"
    hints = academic_gemini.academic_seller_hints(payload.flower_type, payload.color)
    return ProductAICopyOut(
        description=f"{payload.name} là mẫu {flower_type} {color} cho {occasion}. Lựa chọn biến thể: {variants}. Giá, tồn và lịch giao cần được kiểm tra trước khi đặt.",
        tags=[flower_type, color, occasion, "hoa tươi"],
        highlights=hints or ["Kiểm tra giá và tồn của từng biến thể", "Xác nhận khung giao trước khi đặt"],
        generation_mode="gemini_seller_hints" if hints else "deterministic_fallback",
    )

@router.post("/products/{product_id}/reviews", response_model=ReviewOut, status_code=201)
def create_product_review(product_id: int, payload: ReviewCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    review = create_review_record(product_id, payload, user, db)
    db.commit()
    db.refresh(review)
    return ReviewOut.model_validate(review).model_copy(update={"customer_name": user.full_name})


def create_review_record(product_id: int, payload: ReviewCreateIn, user: User, db: Session) -> Review:
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể đánh giá sản phẩm")
    order = receipt_service.lock_order_for_receipt(db, payload.order_id)
    if not order or order.customer_id != user.id or product_id not in receipt_service.verified_products(db, order):
        raise HTTPException(403, "Chưa xác minh khách hàng đã nhận đủ số lượng sản phẩm này.")
    product = db.scalar(select(Product).where(Product.id == product_id).with_for_update())
    if db.scalar(select(Review).where(Review.customer_id == user.id, Review.product_id == product_id, Review.order_id == order.id)):
        raise HTTPException(409, "Bạn đã đánh giá sản phẩm này trong đơn hàng")
    review = Review(customer_id=user.id, product_id=product_id, order_id=order.id, rating=payload.rating, comment=payload.comment.strip() if payload.comment else None)
    db.add(review)
    db.flush()
    review_service.rebuild_product_reviews(db, product)
    return review

@router.get("/cart")
def get_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể sử dụng giỏ hàng")
    cart = db.scalar(select(Cart).options(selectinload(Cart.items).selectinload(CartItem.product), selectinload(Cart.items).selectinload(CartItem.variant)).where(Cart.user_id == user.id))
    if not cart: return {"items": [], "total": 0}
    rows=[]; total=Decimal("0")
    for item in cart.items:
        opts=db.scalars(select(ProductOption).where(ProductOption.product_id==item.product_id, ProductOption.id.in_(item.option_ids or [-1]))).all() if item.option_ids else []
        option_total=sum((o.price for o in opts),Decimal("0")); unit=item.custom_unit_price if item.custom_unit_price is not None else item.variant.price; quoted_unit = _accepted_quote_price(db, item)
        quote_price_changed = quoted_unit is not None and quoted_unit != unit + option_total
        line=(unit+option_total)*item.quantity; total += line

        shop=item.product.shop
        variant_img = item.variant.image_urls[0] if (item.variant and item.variant.image_urls) else None
        prod_img = variant_img or item.product.image_url or (item.product.image_urls[0] if (item.product and item.product.image_urls) else None)
        img_list = item.variant.image_urls if (item.variant and item.variant.image_urls) else (item.product.image_urls or [])
        commerce_issue = None
        try:
            validate_commerce_status(shop, item.product, item.variant)
        except DeliveryValidationError as error:
            commerce_issue = error.code
        if shop is None:
            commerce_issue = "SHOP_INACTIVE"
        elif commerce_issue is None and len(opts) != len(set(item.option_ids or [])):
            commerce_issue = "OPTION_UNAVAILABLE"
        if quote_price_changed:
            commerce_issue = "QUOTE_PRICE_CHANGED"
        rows.append({"id":item.id,"product_id":item.product_id,"variant_id":item.variant_id,"name":item.product.name,"variant_name":item.variant.name,"image_url":prod_img,"image_urls":img_list,"quantity":item.quantity,"unit_price":unit,"custom_unit_price":item.custom_unit_price,"option_ids":item.option_ids or [],"options":[{"id":o.id,"name":o.name,"price":o.price} for o in opts],"option_total":option_total,"line_total":line,"shop_id":shop.id if shop else None,"shop_name":shop.name if shop else None,"delivery_fee":None,"commerce_issue":commerce_issue,"availability_type":item.variant.availability_type,"shipping_method":item.variant.shipping_method,"minimum_preorder_days":item.variant.minimum_preorder_days,"preparation_time_days":item.variant.preparation_time_days,"daily_capacity":item.variant.daily_capacity,"stock_quantity":sellable_stock(item.variant, _business_today())})
    return {"id":cart.id,"items":rows,"total":total,"delivery_fee_configured":False}

def _lock_cart_writer(db, customer_id):
    _acquire_sqlite_write_lock(db, "Cart is being updated")
    db.execute(select(User.id).where(User.id == customer_id).with_for_update()).scalar_one()


@router.post("/cart/items")
def add_cart(payload: CartItemIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể sử dụng giỏ hàng")
    _lock_cart_writer(db, user.id)
    cart=db.scalar(select(Cart).where(Cart.user_id==user.id)); product=db.get(Product,payload.product_id); variant=db.get(ProductVariant,payload.variant_id)
    if not cart or not product or not variant or variant.product_id != product.id: raise HTTPException(404,"Product or variant not found")
    try:
        validate_commerce_status(product.shop, product, variant)
    except DeliveryValidationError as exc:
        raise HTTPException(409, exc.message)
    valid_options=db.scalars(select(ProductOption).where(ProductOption.product_id==product.id, ProductOption.id.in_(payload.option_ids or [-1]))).all() if payload.option_ids else []
    if len(valid_options)!=len(set(payload.option_ids)): raise HTTPException(400,"Invalid product option")
    # A cart line is unique by product + variant + selected options.
    # The previous implementation merged different option combinations into one
    # line, e.g. the same bouquet with/without chocolate.
    option_ids = sorted(set(payload.option_ids or []))
    cart_items = db.scalars(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.product_id == product.id,
            CartItem.variant_id == variant.id,
        )
    ).all()
    item = next((x for x in cart_items if sorted(x.option_ids or []) == option_ids and x.custom_unit_price is None), None)
    requested_quantity = (item.quantity if item else 0) + payload.quantity
    if requested_quantity > CART_INTEGER_MAX:
        raise HTTPException(409, "Tổng số lượng của dòng vượt giới hạn lưu trữ giỏ hàng.")
    if variant.availability_type in {"IN_STOCK","SAME_DAY"} and requested_quantity > sellable_stock(variant, _business_today()):
        raise HTTPException(409, "Số lượng vượt quá tồn kho hiện có")
    if item:
        item.quantity = requested_quantity
    else:
        item = CartItem(
            cart_id=cart.id,
            product_id=product.id,
            variant_id=variant.id,
            quantity=payload.quantity,
            option_ids=option_ids,
        )
        db.add(item)
        db.flush()
    cart_item_id = item.id
    db.commit()
    return {"message": "added", "cart_item_id": cart_item_id}

@router.delete("/cart/items/{item_id}")
def delete_cart_item(item_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể sử dụng giỏ hàng")
    _lock_cart_writer(db, user.id)
    item=db.get(CartItem,item_id)
    if not item: raise HTTPException(404,"Cart item not found")
    cart=db.get(Cart,item.cart_id)
    if not cart or cart.user_id!=user.id: raise HTTPException(403,"Forbidden")
    db.delete(item); db.commit(); return {"message":"deleted"}

@router.put("/cart/items/{item_id}")
def update_cart_item(item_id: int, payload: CartItemQuantityIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể sử dụng giỏ hàng")
    _lock_cart_writer(db, user.id)
    item = db.scalar(select(CartItem).options(selectinload(CartItem.product), selectinload(CartItem.variant)).where(CartItem.id == item_id).with_for_update())
    if not item:
        raise HTTPException(404, "Không tìm thấy sản phẩm trong giỏ")
    cart = db.get(Cart, item.cart_id)
    if not cart or cart.user_id != user.id:
        raise HTTPException(403, "Forbidden")
    try:
        validate_commerce_status(item.product.shop, item.product, item.variant)
    except DeliveryValidationError as exc:
        raise HTTPException(409, exc.message)
    if item.variant.availability_type in {"IN_STOCK","SAME_DAY"} and payload.quantity > sellable_stock(item.variant, _business_today()):
        raise HTTPException(409, "Số lượng vượt quá tồn kho hiện có")
    item.quantity = payload.quantity
    db.commit()
    return {"message": "updated", "quantity": item.quantity}

@router.get("/vouchers", response_model=list[VoucherOut])
def list_vouchers(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role not in {"ADMIN", "SELLER"}:
        raise HTTPException(403, "Chỉ quản trị viên hoặc seller mới có thể quản lý voucher")
    stmt = select(Voucher).order_by(Voucher.id.desc())
    if user.role == "SELLER":
        seller = _seller_for_user(user, db)
        stmt = stmt.where((Voucher.seller_id == seller.id) | (Voucher.scope == "PLATFORM"))
    return [_voucher_view(db, voucher) for voucher in db.scalars(stmt)]


def _voucher_view(db, voucher):
    terms = commercial_vouchers.get_terms(db, voucher.id)
    details = {field: terms[field] for field in commercial_vouchers.FIELDS} if terms else {}
    if terms:
        policy = commercial_vouchers.funding_policy(db, voucher)
        details["funded_by"] = policy["funded_by"] if policy else terms["funded_by"]
        details["is_active"] = terms["enabled"] and (bool(policy) or terms["funded_by"] == "SELLER")
        details["can_toggle_academic_activation"] = bool(terms.get("academic_activation"))
    return VoucherOut.model_validate(voucher).model_copy(update=details)


class VoucherFundingDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    funded_by: Literal["SELLER", "PLATFORM", "CO_FUNDED"]
    platform_bps: Annotated[int, Field(strict=True, ge=0, le=10000)]
    commission_basis: Literal["CUSTOMER_GOODS", "SELLER_GOODS_BEFORE_COMMISSION"]
    refund_budget: Literal["RETAIN", "PRORATE_VERIFIED_LINES"]


def _voucher_funding_admin(db, user, voucher_id):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin để quản lý chính sách tài trợ")
    if not commercial_vouchers.available(db) or not db.get(Voucher, voucher_id):
        raise HTTPException(404, "Không tìm thấy voucher Commercial")


@router.post("/admin/vouchers/{voucher_id}/funding-drafts", status_code=201)
def create_voucher_funding_draft(voucher_id: int, payload: VoucherFundingDraftIn,
                                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    _voucher_funding_admin(db, user, voucher_id)
    bounds = {"SELLER": (0, 0), "PLATFORM": (10000, 10000), "CO_FUNDED": (1, 9999)}
    low, high = bounds[payload.funded_by]
    if not low <= payload.platform_bps <= high:
        raise HTTPException(422, "Tỷ lệ không khớp với nguồn tài trợ")
    draft = db.execute(text("""
        INSERT INTO public.commercial_voucher_funding_drafts
            (voucher_id, funded_by, platform_bps, commission_basis, refund_budget, created_by)
        VALUES (:voucher_id, :funded_by, :platform_bps, :commission_basis, :refund_budget, :actor)
        RETURNING id, status, funded_by, platform_bps, commission_basis, refund_budget
    """), {**payload.model_dump(), "voucher_id": voucher_id, "actor": user.id}).mappings().one()
    db.commit()
    return dict(draft)


@router.get("/admin/vouchers/{voucher_id}/funding-drafts")
def list_voucher_funding_drafts(voucher_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _voucher_funding_admin(db, user, voucher_id)
    drafts = db.execute(text("""
        SELECT d.id, CASE WHEN a.id IS NULL THEN d.status
                WHEN a.id=MAX(a.id) OVER () THEN 'APPROVED' ELSE 'RETIRED' END AS status,
            d.funded_by, d.platform_bps, d.commission_basis, d.refund_budget, d.created_by, d.created_at,
            a.approved_by, a.approved_at
        FROM public.commercial_voucher_funding_drafts d
        LEFT JOIN public.commercial_voucher_funding_approvals a ON a.draft_id=d.id
        WHERE d.voucher_id = :voucher_id ORDER BY d.id DESC LIMIT 50
    """), {"voucher_id": voucher_id}).mappings()
    return {"drafts": [dict(row) for row in drafts],
            "can_approve": settings.commercial_data_mode == "TEST" and finance_reconciliation.can_review(user)}


@router.post("/admin/vouchers/{voucher_id}/funding-drafts/{draft_id}/approve",
             dependencies=[Depends(finance_approval.confirm_sensitive)])
def approve_voucher_funding(voucher_id: int, draft_id: int, user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    _voucher_funding_admin(db, user, voucher_id)
    if settings.commercial_data_mode != "TEST" or not finance_reconciliation.can_review(user):
        raise HTTPException(403, "Cần Admin tài chính trên môi trường TEST để duyệt nguồn tài trợ")
    policy = commercial_vouchers.approve_funding(db, voucher_id, draft_id, user.id)
    db.commit()
    return policy

@router.post("/vouchers", response_model=VoucherOut, status_code=201)
def create_voucher(payload: VoucherCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    academic = settings.self_hosted_academic
    if academic:
        commercial_vouchers.require_academic_writer(db, user)
        if payload.funded_by != "SELLER" or payload.target_segment or payload.allow_partial_discount:
            raise HTTPException(422, "Voucher học thuật chỉ dùng ngân sách nhà bán và phạm vi sản phẩm hoặc SKU")
        amounts = [payload.max_discount, payload.min_subtotal]
        if payload.discount_type == "FIXED":
            amounts.append(payload.discount_value)
        if any(amount is not None and amount != amount.to_integral_value() for amount in amounts):
            raise HTTPException(422, "Các khoản tiền voucher học thuật phải là số nguyên VND")
        if payload.is_active and payload.ends_at is not None and payload.ends_at <= _legacy_utc_now():
            raise HTTPException(422, "Không thể bật voucher đã hết hạn")
    if user.role not in {"ADMIN", "SELLER"}:
        raise HTTPException(403, "Chỉ quản trị viên hoặc seller mới có thể tạo voucher")
    code = payload.code
    if db.scalar(select(Voucher).where(Voucher.code == code)):
        raise HTTPException(409, "Mã voucher đã tồn tại")
    seller_id = None
    if user.role == "SELLER":
        seller = _seller_for_user(user, db); seller_id = seller.id
        if payload.funded_by in {"CO_FUNDED", "PLATFORM"}:
            raise HTTPException(403, "Cần quyền Admin để đề xuất ngân sách của sàn")
        if payload.scope != "SHOP":
            raise HTTPException(403, "Seller chỉ được tạo voucher theo shop")
        shop = db.scalar(select(Shop).where(Shop.id == payload.shop_id, Shop.seller_id == seller.id))
        if not shop: raise HTTPException(403, "Shop không thuộc seller")
    elif payload.shop_id is not None and not db.get(Shop, payload.shop_id):
        raise HTTPException(404, "Không tìm thấy cửa hàng của voucher")
    voucher = Voucher(code=code, seller_id=seller_id,
                      **payload.model_dump(exclude={"code"} | commercial_vouchers.FIELDS))
    if payload.funded_by:
        # An older Backend must not apply a voucher whose terms it cannot read.
        voucher.is_active = False
    db.add(voucher)
    try:
        if payload.funded_by:
            db.flush()
            commercial_vouchers.save_terms(
                db, voucher, payload.model_dump(include=commercial_vouchers.FIELDS), payload.is_active and not academic,
            )
        if academic:
            commercial_vouchers.register_academic_voucher(db, voucher.id, payload.is_active)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        if db.scalar(select(Voucher.id).where(Voucher.code == code)) is not None:
            raise HTTPException(409, "Mã voucher đã tồn tại") from None
        raise
    db.refresh(voucher)
    return _voucher_view(db, voucher)


class AcademicVoucherActivationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)


@router.patch("/seller/vouchers/{voucher_id}/activation", response_model=VoucherOut)
def set_seller_voucher_activation(
    voucher_id: int, payload: AcademicVoucherActivationIn,
    user: User = Depends(current_user), db: Session = Depends(get_db),
):
    commercial_vouchers.require_academic_writer(db, user)
    if not 0 < voucher_id <= 2_147_483_647:
        raise HTTPException(404, "Không tìm thấy voucher học thuật thuộc cửa hàng")
    seller = _seller_for_user(user, db)
    voucher = db.scalar(select(Voucher).join(Shop, Shop.id == Voucher.shop_id).where(
        Voucher.id == voucher_id, Voucher.scope == "SHOP", Voucher.seller_id == seller.id,
        Shop.seller_id == seller.id,
    ).with_for_update(of=Voucher))
    if not voucher:
        raise HTTPException(404, "Không tìm thấy voucher học thuật thuộc cửa hàng")
    if payload.is_active and voucher.ends_at is not None and voucher.ends_at <= _legacy_utc_now():
        raise HTTPException(422, "Không thể bật voucher đã hết hạn")
    commercial_vouchers.set_academic_activation(db, voucher.id, payload.is_active)
    result = _voucher_view(db, voucher)
    db.commit()
    return result


def _parse_cart_item_ids(raw: str | None) -> set[int] | None:
    """Parse an optional comma-separated cart-line filter for quote/voucher.

    Returns None when no filter was sent so existing API clients keep the
    legacy "whole cart" behaviour.
    """
    if raw is None:
        return None
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not re.fullmatch(r"[0-9]{1,10}", part) or not 0 < int(part) <= CART_INTEGER_MAX:
            raise HTTPException(400, "Danh sách dòng hàng đã chọn không hợp lệ.")
        ids.add(int(part))
    return ids


@router.post("/vouchers/validate", response_model=VoucherApplyOut)
def validate_voucher(
    code: Annotated[str, Query(min_length=1, max_length=40)], cart_item_ids: str | None = None, user: User = Depends(current_user),
    db: Session = Depends(get_db), delivery_type: str = "STANDARD", delivery_date: date | None = None,
    time_slot: str = "17:00-18:00", shipping_city: str | None = None, shipping_district: str | None = None,
    address_id: int | None = None, latitude: Decimal | None = None, longitude: Decimal | None = None,
    loyalty_points: int = 0, mixed_shop_id: Annotated[int | None, Query(ge=1, le=CART_INTEGER_MAX)] = None,
    payment_method: Literal["COD", "WALLET", "PAYOS", "DEMO", "QR_BANKING"] | None = None,
):
    if address_id is None and (latitude is None or longitude is None):
        raise HTTPException(503, DELIVERY_TOTAL_UNAVAILABLE)
    quote = delivery_quote(delivery_type=delivery_type, delivery_date=delivery_date, time_slot=time_slot,
                           shipping_city=shipping_city, shipping_district=shipping_district, address_id=address_id,
                           latitude=latitude, longitude=longitude, cart_item_ids=cart_item_ids, user=user, db=db,
                           voucher_code=code, loyalty_points=loyalty_points, mixed_shop_id=mixed_shop_id, payment_method=payment_method)
    if quote["reason"] == "CART_EMPTY":
        raise HTTPException(400, "Vui lòng chọn lại sản phẩm trong giỏ hàng")
    if not quote["eligible"] or quote["total_fee"] is None:
        raise HTTPException(503, DELIVERY_TOTAL_UNAVAILABLE)
    return {"code": quote["voucher_code"], "subtotal": quote["subtotal"],
            "discount_amount": quote["voucher_discount_vnd"], "total": quote["total_amount"],
            "delivery_quote": quote}


_ORDER_AMOUNT_MAX = Decimal("9999999999.99")  # Numeric(12,2) on order snapshots.


def _checkout_line(db, item):
    options = db.scalars(select(ProductOption).where(
        ProductOption.product_id == item.product_id, ProductOption.id.in_(item.option_ids)
    )).all() if item.option_ids else []
    if len(options) != len(set(item.option_ids or [])):
        raise HTTPException(400, f"Invalid product option for {item.product.name}")
    base_unit = item.custom_unit_price if item.custom_unit_price is not None else item.variant.price
    option_total = sum((option.price for option in options), Decimal("0"))
    quoted_unit = _accepted_quote_price(db, item)
    unit = base_unit + option_total
    if quoted_unit is not None and quoted_unit != unit:
        raise HTTPException(409, "Giá phụ kiện đã thay đổi. Hãy yêu cầu shop báo giá lại.")
    if not base_unit.is_finite() or not unit.is_finite() or base_unit < 0 or unit < 0 or item.quantity < 1:
        raise HTTPException(409, "Giá hoặc số lượng sản phẩm không hợp lệ. Vui lòng cập nhật giỏ hàng.")
    amount = commercial_money.round_amount(unit * item.quantity, commercial_money.quantum())
    if max(unit, amount) > _ORDER_AMOUNT_MAX:
        raise HTTPException(409, "Giá trị dòng hàng vượt giới hạn lưu trữ đơn hàng. Hãy giảm số lượng.")
    return item, unit, amount, options


def _require_mixed_checkout(shop_id, user_id, cart_item_ids):
    if shop_id is None:
        return
    if not settings.mixed_checkout_available or not settings.commercial_checkout_available_for(user_id):
        raise HTTPException(403, "Thanh toán theo nhóm chưa được mở cho tài khoản này.")
    if not cart_item_ids:
        raise HTTPException(422, "Chọn rõ các dòng hàng trong nhóm.")


def _require_mixed_shop(shop_id, shops):
    if shop_id is not None and set(shops) != {shop_id}:
        raise HTTPException(409, "Nhóm thanh toán phải chứa dòng hàng của đúng một Shop.")


def _local_quote_voucher_terms(freight, stack):
    if not freight:
        return None
    return {"freight": freight, **({"shop": stack.quote_binding()} if stack else {})}


class MixedVoucherGroupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shop_id: CartPositiveInteger
    fulfillment: Literal["INTERNAL", "EXTERNAL"]
    cart_item_ids: list[CartPositiveInteger] = Field(min_length=1, max_length=100)


class MixedVoucherPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voucher_code: str = Field(min_length=3, max_length=40)
    groups: list[MixedVoucherGroupIn] = Field(min_length=1, max_length=20)


class MixedVoucherQuoteProof(BaseModel):
    model_config = ConfigDict(extra='forbid')
    token: Annotated[str, Field(min_length=1, max_length=1024)]
    service_date: date
    net_freight_vnd: Annotated[int, Field(strict=True, ge=0, le=9_999_999_999)] | None = None
    payment_method: Literal["COD", "WALLET", "PAYOS"] | None = None


class MixedVoucherStackPreviewIn(MixedVoucherPreviewIn):
    shop_voucher_codes: dict[Annotated[str, Field(pattern=r'^[1-9][0-9]{0,9}$')],
                             Annotated[str, Field(min_length=3, max_length=40)]] = Field(default_factory=dict, max_length=20)
    quote_proofs: dict[str, MixedVoucherQuoteProof] = Field(default_factory=dict, max_length=20)


class ShippingVoucherQuoteGroupIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shop_id: CartPositiveInteger
    fulfillment: Literal['INTERNAL', 'EXTERNAL']
    destination: Annotated[str, Field(pattern=r'^[0-9]{2}$')]
    gross_goods_vnd: Annotated[int, Field(strict=True, ge=0, le=9_999_999_999)]
    original_shipping_vnd: Annotated[int, Field(strict=True, ge=0, le=9_999_999_999)]
    driver_entitlement_vnd: Annotated[int, Field(strict=True, ge=0, le=9_999_999_999)]


class ShippingVoucherPreviewProofIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group: ShippingVoucherQuoteGroupIn
    cart_item_ids: list[CartPositiveInteger] = Field(min_length=1, max_length=100)
    service_date: date
    token: Annotated[str, Field(min_length=1, max_length=1024)]
    payment_method: Literal['COD', 'PAYOS'] | None = None


class ShippingVoucherPreviewIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_to_upper=True, str_strip_whitespace=True)
    voucher_code: Annotated[str, Field(pattern=r'^[A-Z0-9a-z][A-Z0-9a-z_-]{2,39}$')]
    proofs: list[ShippingVoucherPreviewProofIn] = Field(min_length=1, max_length=20)


class ShippingVoucherHoldIn(ShippingVoucherPreviewIn):
    hold_id: UUID
    expected_discounts_vnd: dict[Annotated[str, Field(pattern=r'^[1-9][0-9]{0,9}:(INTERNAL|EXTERNAL)$')],
                                 Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)]] = Field(min_length=1, max_length=20)


class ShippingVoucherIssueIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: Annotated[str, Field(pattern=r'^[A-Z0-9][A-Z0-9_-]{2,39}$')]
    funding_source: Literal['PLATFORM_FUNDED', 'SELLER_FUNDED']
    fulfillment: list[Literal['INTERNAL', 'EXTERNAL']] = Field(min_length=1, max_length=2)
    payment_method: Literal['COD', 'PAYOS'] | None = None
    shop_id: CartPositiveInteger | None = None
    customer_id: CartPositiveInteger | None = None
    destination_codes: list[Annotated[str, Field(pattern=r'^[0-9]{2}$')]] = Field(default_factory=list, max_length=34)
    starts_at: VoucherScheduleDateTime
    ends_at: VoucherScheduleDateTime
    min_subtotal_vnd: Annotated[int, Field(strict=True, ge=0, le=9_999_999_999)] = 0
    max_discount_vnd: Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)] | None = None
    fixed_vnd: Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)] | None = None
    percentage_bps: Annotated[int, Field(strict=True, gt=0, le=10_000)] | None = None
    usage_limit: CartPositiveInteger
    per_customer_limit: CartPositiveInteger
    budget_vnd: Annotated[int, Field(strict=True, gt=0, le=999_999_999_999)]


def _create_shipping_voucher(db, user, payload, funding_source):
    if (payload.starts_at.utcoffset() is None or payload.ends_at.utcoffset() is None or
            payload.starts_at >= payload.ends_at or (payload.fixed_vnd is None) == (payload.percentage_bps is None)
            or len(set(payload.fulfillment)) != len(payload.fulfillment)
            or len(set(payload.destination_codes)) != len(payload.destination_codes)
            or payload.per_customer_limit > payload.usage_limit):
        raise HTTPException(422, 'Kiểm tra thời hạn, phạm vi, lượt và hình thức giảm cước.')
    if len(payload.fulfillment) != 1:
        raise HTTPException(409, 'Chọn đúng một phương thức giao cho mã voucher cước.')
    if payload.fulfillment == ['INTERNAL'] and not local_goods_vouchers.available(db):
        raise HTTPException(409, 'Chưa mở voucher cước COD nội thành trên TEST.')
    issued = shipping_voucher_orders.issue(db, user, payload, expected_source=funding_source)
    db.commit()
    return issued


@router.post('/admin/shipping-vouchers', status_code=201, dependencies=[Depends(finance_approval.confirm_sensitive)])
def create_platform_shipping_voucher(payload: ShippingVoucherIssueIn, user: User = Depends(current_user),
                                     db: Session = Depends(get_db)):
    return _create_shipping_voucher(db, user, payload, 'PLATFORM_FUNDED')


@router.post('/seller/shipping-vouchers', status_code=201)
def create_seller_shipping_voucher(payload: ShippingVoucherIssueIn, user: User = Depends(current_user),
                                   db: Session = Depends(get_db)):
    return _create_shipping_voucher(db, user, payload, 'SELLER_FUNDED')


@router.get('/admin/shipping-vouchers/{code}/budget')
def shipping_voucher_budget(code: str, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return shipping_voucher_orders.financial_summary(db, user, code.strip().upper())


def _require_shipping_voucher_hold(db, user, response):
    _require_customer_role(user)
    if not settings.commercial_checkout_available_for(user.id):
        raise HTTPException(403, 'Tài khoản chưa được mở checkout trên TEST.')
    shipping_voucher_preview.require_hold_schema(db)
    response.headers['Cache-Control'] = 'no-store'


def _verify_shipping_hold_cart(db, user, proofs):
    ids = {line_id for proof in proofs for line_id in proof.cart_item_ids}
    cart, shops = _quote_cart(db, user.id, ids)
    db.scalars(select(Shop).where(Shop.id.in_(shops)).order_by(Shop.id)
               .with_for_update(read=True).execution_options(populate_existing=True)).all()
    db.scalars(select(Product).where(Product.id.in_({line.product_id for line in cart})).order_by(Product.id)
               .with_for_update(read=True).execution_options(populate_existing=True)).all()
    db.scalars(select(ProductVariant).where(ProductVariant.id.in_({line.variant_id for line in cart}))
               .order_by(ProductVariant.id).with_for_update(read=True).execution_options(populate_existing=True)).all()
    by_id = {line.id: line for line in cart}
    for proof in proofs:
        if proof.service_date < _business_today():
            raise HTTPException(409, 'Ngày giao của nhóm đã qua. Vui lòng lấy lại báo giá.')
        goods = Decimal(0)
        for line_id in proof.cart_item_ids:
            line = by_id[line_id]
            if (not line.product or not line.product.shop or not line.variant
                    or line.product.shop_id != proof.group.shop_id
                    or line.variant.shipping_method not in {proof.group.fulfillment, 'BOTH'}):
                raise HTTPException(409, 'Dòng hàng không còn thuộc nhóm đã báo giá.')
            try:
                validate_commerce_status(line.product.shop, line.product, line.variant)
            except DeliveryValidationError as error:
                raise HTTPException(409, error.message) from error
            if not availability_for_variant(line.variant, proof.service_date, db, line.quantity)[0]:
                raise HTTPException(409, 'Tồn kho hoặc công suất của nhóm đã đổi. Vui lòng lấy lại báo giá.')
            goods += _checkout_line(db, line)[2]
        if goods != proof.group.gross_goods_vnd:
            raise HTTPException(409, 'Tiền hàng đã đổi. Vui lòng lấy lại báo giá.')


@router.post('/orders/mixed/shipping-voucher-preview')
def preview_mixed_shipping_voucher(payload: ShippingVoucherPreviewIn, response: Response,
                                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    if not settings.commercial_checkout_available_for(user.id):
        raise HTTPException(403, 'Tài khoản chưa được mở checkout trên TEST.')
    response.headers['Cache-Control'] = 'no-store'
    return shipping_voucher_preview.preview(db, user.id, payload.voucher_code, payload.proofs)


@router.post('/orders/mixed/shipping-voucher-holds')
def hold_mixed_shipping_voucher(payload: ShippingVoucherHoldIn, response: Response,
                                user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_shipping_voucher_hold(db, user, response)
    _lock_mixed_voucher_customer(db, user)
    data, created = shipping_voucher_preview.create_hold(db, user.id, payload,
        verify_cart=lambda proofs: _verify_shipping_hold_cart(db, user, proofs))
    db.commit()
    if created:
        response.status_code = 201
    return data


@router.get('/orders/mixed/shipping-voucher-holds/{hold_id}')
def read_mixed_shipping_voucher_hold(hold_id: UUID, response: Response,
                                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_shipping_voucher_hold(db, user, response)
    return shipping_voucher_preview.read_hold(db, user.id, str(hold_id))


@router.post('/orders/mixed/shipping-voucher-holds/{hold_id}/cancel')
def cancel_mixed_shipping_voucher_hold(hold_id: UUID, response: Response,
                                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_shipping_voucher_hold(db, user, response)
    _lock_mixed_voucher_customer(db, user)
    data = shipping_voucher_preview.close_hold(db, user.id, str(hold_id))
    db.commit()
    return data


class MixedVoucherReservationIn(MixedVoucherPreviewIn):
    plan_id: UUID
    expected_discount_vnd: Annotated[int, Field(strict=True, gt=0, le=999_999_999_999)]
    quote_proofs: dict[Annotated[str, Field(pattern=r'^[1-9][0-9]{0,9}:(INTERNAL|EXTERNAL)$')],
                       MixedVoucherQuoteProof] = Field(min_length=1, max_length=20)
    expected_group_discounts_vnd: dict[Annotated[str, Field(pattern=r'^[1-9][0-9]{0,9}:(INTERNAL|EXTERNAL)$')],
                                       Annotated[int, Field(strict=True, ge=0, le=999_999_999_999)]] = Field(min_length=1, max_length=20)


def _mixed_quote_proof(db, customer_id, shop_id, fulfillment, service_date, lines, expires_at,
                       *, net_freight, payment_method):
    if shop_id is None or not mixed_voucher_reservations.schema_present(db):
        return None
    pricing = {'net_freight_vnd': int(net_freight), 'payment_method': payment_method}
    digest = mixed_voucher_reservations.eligibility_digest(
        customer_id, shop_id, fulfillment, service_date, lines, pricing=pricing)
    return {'token': issue_delivery_quote(digest, settings.jwt_secret.get_secret_value(), expires_at=expires_at),
            'service_date': service_date, **pricing}


@router.get('/orders/mixed/voucher-support')
def mixed_voucher_support(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    response.headers['Cache-Control'] = 'no-store'
    return {'available': settings.mixed_checkout_available and settings.commercial_checkout_available_for(user.id)
                         and mixed_voucher_reservations.schema_present(db)}


def _mixed_voucher_group_budgets(payload, user_id, db, lines, line_groups, *, lock):
    proofs = payload.quote_proofs
    lines_by_group = defaultdict(list)
    for item, gross in lines:
        lines_by_group[line_groups[item.id]].append((item, gross))
    if (lock or proofs) and set(proofs) != {f'{shop}:{method}' for shop, method in lines_by_group}:
        raise HTTPException(422, 'Cần báo giá còn hiệu lực cho từng nhóm.')
    budgets = {}
    for (shop, method), group_lines in lines_by_group.items():
        key = f'{shop}:{method}'
        proof = proofs.get(key)
        pricing = None
        if proof is not None:
            if proof.net_freight_vnd is not None:
                pricing = {'net_freight_vnd': proof.net_freight_vnd, 'payment_method': proof.payment_method}
            digest = mixed_voucher_reservations.eligibility_digest(
                user_id, shop, method, proof.service_date, group_lines, pricing=pricing)
            if (proof.service_date < _business_today() or
                    not verified_delivery_quote_id(proof.token, digest, settings.jwt_secret.get_secret_value())):
                raise HTTPException(409, 'Báo giá gốc của nhóm đã thay đổi. Vui lòng lấy lại báo giá.')
            if lock and any(not availability_for_variant(item.variant, proof.service_date, db, item.quantity)[0]
                            for item, _ in group_lines):
                raise HTTPException(409, 'Một nhóm đã thay đổi tồn kho hoặc công suất. Vui lòng lấy lại báo giá.')
        payment_method = 'PAYOS' if method == 'EXTERNAL' else proof.payment_method if pricing else None
        minimum = minimum_order_payable.voucher_minimum_for(payment_method)
        gross = sum(amount for _, amount in group_lines)
        freight = pricing['net_freight_vnd'] if pricing else 0
        budgets[key] = int(minimum_order_payable.limit_goods_discount(gross, freight, gross, minimum))
    return budgets


def _mixed_voucher_plan(payload, user, db, *, lock=False, shop_codes=None):
    from app.services.mixed_voucher_allocation import VoucherAllocationTarget, allocate_mixed_voucher

    line_groups = {}
    group_keys = {(group.shop_id, group.fulfillment) for group in payload.groups}
    selected_count = sum(len(group.cart_item_ids) for group in payload.groups)
    if len(group_keys) != len(payload.groups) or selected_count > 100:
        raise HTTPException(422, "Mỗi Shop và cách giao tạo một nhóm, tối đa 100 dòng.")
    for group in payload.groups:
        key = (group.shop_id, group.fulfillment)
        for line_id in group.cart_item_ids:
            if line_id in line_groups:
                raise HTTPException(422, "Mỗi dòng giỏ chỉ được thuộc một nhóm.")
            line_groups[line_id] = key
    _require_mixed_checkout(payload.groups[0].shop_id, user.id, line_groups)
    cart, shops = _quote_cart(db, user.id, line_groups.keys())
    if lock:
        db.scalars(select(Shop).where(Shop.id.in_(shops)).order_by(Shop.id)
                   .with_for_update(read=True).execution_options(populate_existing=True)).all()
        db.scalars(select(Product).where(Product.id.in_({item.product_id for item in cart})).order_by(Product.id)
                   .with_for_update(read=True).execution_options(populate_existing=True)).all()
        db.scalars(select(ProductVariant).where(ProductVariant.id.in_({item.variant_id for item in cart}))
                   .order_by(ProductVariant.id).with_for_update(read=True).execution_options(populate_existing=True)).all()
    subtotals = defaultdict(Decimal)
    lines = []
    for item in cart:
        shop_id, method = line_groups[item.id]
        if not item.product or not item.variant or not item.product.shop or item.product.shop_id != shop_id:
            raise HTTPException(409, "Dòng giỏ hàng không thuộc đúng nhóm đã chọn.")
        if item.variant.shipping_method not in {method, "BOTH"}:
            raise HTTPException(409, "SKU không hỗ trợ cách giao của nhóm.")
        try:
            validate_commerce_status(item.product.shop, item.product, item.variant)
        except DeliveryValidationError as error:
            raise HTTPException(409, error.message) from error
        gross = _checkout_line(db, item)[2]
        subtotals[shop_id] += gross
        lines.append((item, gross))
    group_budgets = _mixed_voucher_group_budgets(payload, user.id, db, lines, line_groups, lock=lock)
    shop_discounts = {}
    if shop_codes:
        if any(int(key) not in subtotals for key in shop_codes):
            raise HTTPException(422, 'Voucher Shop cần thuộc cửa hàng có dòng hàng được chọn.')
        remaining = {item.id: gross for item, gross in lines}
        for shop_key, code in sorted(shop_codes.items(), key=lambda entry: int(entry[0])):
            shop_id = int(shop_key)
            shop_lines = [(item, gross) for item, gross in lines if line_groups[item.id][0] == shop_id]
            shop_voucher, amount, _, covered, _ = _price_checkout_voucher(
                db, user.id, code, {shop_id: subtotals[shop_id]}, lines=shop_lines, mixed_shop_id=shop_id,
                defer_budget=True)
            shop_funding = commercial_vouchers.funding_policy(db, shop_voucher)
            allocations = allocate_mixed_voucher(
                (VoucherAllocationTarget(item.id, '%s:%s' % line_groups[item.id], int(gross))
                 for item, gross in shop_lines if item.id in covered and gross > 0),
                discount_vnd=int(amount), platform_bps=shop_funding['platform_bps'] if shop_funding else 0,
                group_budgets=group_budgets)
            actual = sum(share.discount_vnd for share in allocations)
            _validate_mixed_voucher_amount(db, shop_voucher, amount, actual)
            shop_discounts[shop_key] = {'code': shop_voucher.code, 'discount_vnd': actual,
                                        'voucher_discount_adjusted': actual != amount,
                                        'lines': [vars(share) for share in allocations]}
            for share in allocations:
                remaining[share.target_id] -= share.discount_vnd
                group_budgets[share.group_key] -= share.discount_vnd
            subtotals[shop_id] -= actual
        platform_lines = [(item, remaining[item.id]) for item, _ in lines]
    else:
        platform_lines = lines
    voucher, discount, _, eligible, _ = _price_checkout_voucher(
        db, user.id, payload.voucher_code, subtotals, lines=platform_lines, lock=lock, platform_preview=True,
        defer_budget=True)
    terms = commercial_vouchers.get_terms(db, voucher.id)
    funding = commercial_vouchers.funding_policy(db, voucher)
    if not terms or not funding or funding["funded_by"] != "PLATFORM" or funding["platform_bps"] != 10000:
        raise HTTPException(409, "Voucher toàn sàn cần tài trợ nền tảng đã được duyệt.")
    targets = [VoucherAllocationTarget(item.id, "%s:%s" % line_groups[item.id], int(gross))
               for item, gross in platform_lines if item.id in eligible and gross > 0]
    shares = allocate_mixed_voucher(targets, discount_vnd=int(discount), platform_bps=funding["platform_bps"],
                                    group_budgets=group_budgets)
    actual = sum(share.discount_vnd for share in shares)
    _validate_mixed_voucher_amount(db, voucher, discount, actual, terms=terms)
    by_group = {f"{shop}:{method}": 0 for shop, method in sorted(group_keys)}
    for share in shares:
        by_group[share.group_key] += share.discount_vnd
    nominal_by_group = dict.fromkeys(by_group, 0)
    for share in allocate_mixed_voucher(targets, discount_vnd=int(discount), platform_bps=funding["platform_bps"]):
        nominal_by_group[share.group_key] += share.discount_vnd
    adjusted_groups = {group for group, amount in by_group.items() if amount != nominal_by_group[group]}
    return voucher, terms, funding, lines, line_groups, eligible, shares, by_group, actual, shop_discounts, adjusted_groups


def _validate_mixed_voucher_amount(db, voucher, nominal, actual, *, terms=None):
    terms = terms if terms is not None else commercial_vouchers.get_terms(db, voucher.id)
    if not actual or (actual != nominal and not (terms and terms["allow_partial_discount"])):
        raise HTTPException(409, {"message": "CHECKOUT_VOUCHER_MINIMUM_CONFLICT"})
    if terms:
        commercial_vouchers.validate_budget(db, voucher.id, actual, terms["budget_vnd"])


@router.post("/orders/mixed/voucher-preview")
def mixed_voucher_preview(payload: MixedVoucherStackPreviewIn, response: Response,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    voucher, _, _, _, _, _, shares, by_group, discount, shop_discounts, adjusted_groups = _mixed_voucher_plan(
        payload, user, db, shop_codes=payload.shop_voucher_codes)
    response.headers["Cache-Control"] = "no-store"
    return {"status": "PREVIEW_ONLY", "discount_vnd": discount, "voucher_discount_adjusted": bool(adjusted_groups),
            "group_discounts_vnd": by_group, "lines": [vars(share) for share in shares],
            **({"shop_vouchers": shop_discounts, "reservation_available": False} if shop_discounts else {}),
            "voucher": {"code": voucher.code, "name": voucher.name, "discount_type": voucher.discount_type,
                        "discount_value": voucher.discount_value, "max_discount": voucher.max_discount,
                        "min_subtotal": voucher.min_subtotal, "ends_at": voucher.ends_at}}


@router.post("/orders/mixed/voucher-reservations")
def reserve_mixed_voucher(payload: MixedVoucherReservationIn, response: Response,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    mixed_voucher_reservations.require_test(db)
    _require_mixed_checkout(payload.groups[0].shop_id, user.id, payload.groups[0].cart_item_ids)
    plan_id = str(payload.plan_id)
    groups = sorted((group.shop_id, group.fulfillment, sorted(group.cart_item_ids)) for group in payload.groups)
    request_hash = mixed_voucher_reservations.stable_hash([payload.voucher_code.strip().upper(),
        payload.expected_discount_vnd, payload.expected_group_discounts_vnd, groups])
    _lock_mixed_voucher_customer(db, user)
    response.headers['Cache-Control'] = 'no-store'
    if mixed_voucher_reservations.request_closed(db, plan_id, user.id):
        raise HTTPException(409, 'Yêu cầu giữ lượt đã đóng. Vui lòng bắt đầu lại.')
    existing = mixed_voucher_reservations.existing_plan(db, plan_id, user.id)
    if existing:
        if existing['request_hash'] != request_hash:
            raise HTTPException(409, 'Phiên voucher đã được dùng với dữ liệu khác.')
        return mixed_voucher_reservations.plan_view(db, existing)
    voucher, terms, funding, lines, line_groups, eligible, shares, by_group, discount, _, adjusted_groups = _mixed_voucher_plan(
        payload, user, db, lock=True)
    if discount != payload.expected_discount_vnd or by_group != payload.expected_group_discounts_vnd:
        raise HTTPException(409, 'Số tiền giảm đã thay đổi. Vui lòng kiểm tra lại ưu đãi.')
    mixed_voucher_reservations.require_no_overlap(db, user.id, line_groups)
    discounts = {share.target_id: share.discount_vnd for share in shares}
    snapshots = defaultdict(list)
    for item, amount in sorted(lines, key=lambda row: row[0].id):
        group_key = line_groups[item.id]
        line = mixed_voucher_reservations.snapshot_line(item, amount) | {
            'discount_vnd': discounts.get(item.id, 0), 'eligible': item.id in eligible}
        if "%s:%s" % group_key in adjusted_groups:
            line['minimum_payable_adjusted'] = True
        snapshots[group_key].append(line)
    reserved = [{'shop_id': shop, 'fulfillment': method, 'discount_vnd': by_group[f'{shop}:{method}'],
                 'cart_snapshot': snapshot} for (shop, method), snapshot in sorted(snapshots.items())
                if by_group[f'{shop}:{method}']]
    result = mixed_voucher_reservations.create_plan(db, plan_id=plan_id, customer_id=user.id, voucher=voucher,
        terms=terms, funding=funding, groups=reserved, request_hash=request_hash, discount_vnd=discount)
    db.commit()
    response.status_code = 201
    return result


def _lock_mixed_voucher_customer(db, user):
    identity = db.execute(select(User.role, User.status, User.session_version)
                          .where(User.id == user.id).with_for_update()).one_or_none()
    if identity is None or tuple(identity) != ('CUSTOMER', 'ACTIVE', user.session_version):
        raise HTTPException(401, 'Phiên đăng nhập đã thay đổi. Vui lòng đăng nhập lại.')


@router.get("/orders/mixed/voucher-reservations/{plan_id}")
def read_mixed_voucher(plan_id: UUID, response: Response, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    _require_customer_role(user)
    mixed_voucher_reservations.require_test(db)
    response.headers['Cache-Control'] = 'no-store'
    plan = mixed_voucher_reservations.existing_plan(db, str(plan_id), user.id)
    if plan is None:
        if mixed_voucher_reservations.request_closed(db, str(plan_id), user.id):
            return {'plan_id': str(plan_id), 'status': 'CANCELLED_UNCOMMITTED'}
        raise HTTPException(404, 'Không tìm thấy phiên voucher.')
    return mixed_voucher_reservations.plan_view(db, plan)


@router.post("/orders/mixed/voucher-reservations/{plan_id}/cancel")
def cancel_mixed_voucher(plan_id: UUID, response: Response, user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    _require_customer_role(user)
    mixed_voucher_reservations.require_test(db)
    _lock_mixed_voucher_customer(db, user)
    result = mixed_voucher_reservations.cancel_unordered(db, str(plan_id), user.id)
    db.commit()
    response.headers['Cache-Control'] = 'no-store'
    return result


def _checkout_voucher(db, customer_id, code, shop_subtotals, *, lines=(), lock=False,
                      mixed_shop_id=None, platform_preview=False):
    return _price_checkout_voucher(
        db, customer_id, code, shop_subtotals, lines=lines, lock=lock, mixed_shop_id=mixed_shop_id,
        platform_preview=platform_preview,
    )[:4]


def _price_checkout_voucher(db, customer_id, code, shop_subtotals, *, lines=(), lock=False,
                      mixed_shop_id=None, platform_preview=False, net_freight=None, payment_method=None, defer_budget=False):
    if code is None:
        return None, Decimal("0"), Decimal("0"), set(), False
    if settings.marketplace_community_enabled and not platform_preview:
        # Follow/save and checkout serialize this account before any Voucher lock.
        db.execute(select(User.id).where(User.id == customer_id).with_for_update())
    query = select(Voucher).where(func.upper(Voucher.code) == code.strip().upper())
    voucher = db.scalar(query.with_for_update() if lock else query)
    if platform_preview and (not voucher or voucher.scope != "PLATFORM"):
        raise HTTPException(409, "Chỉ voucher toàn sàn được xem phân bổ qua nhiều nhóm.")
    if mixed_shop_id is not None and voucher and voucher.scope != "SHOP":
        raise HTTPException(409, "Voucher toàn sàn chưa áp dụng chung cho các nhóm thanh toán độc lập.")
    terms = commercial_vouchers.get_terms(db, voucher.id) if voucher else None
    products = set(terms["product_ids"]) if terms else set()
    variants = set(terms["variant_ids"]) if terms else set()
    eligible = {
        item.id: gross for item, gross in lines
        if voucher and (voucher.scope == "PLATFORM" or item.product.shop_id == voucher.shop_id)
        and (not products and not variants or item.product_id in products or item.variant_id in variants)
    }
    eligible_subtotal = sum((amount for shop_id, amount in shop_subtotals.items()
                             if not voucher or voucher.scope == "PLATFORM" or shop_id == voucher.shop_id), Decimal("0"))
    if products or variants:
        eligible_subtotal = sum(eligible.values(), Decimal(0))
    discount = _voucher_discount(voucher, customer_id, eligible_subtotal, set(shop_subtotals), db,
                                 active=terms["enabled"] if terms else None)
    nominal_discount = discount
    if net_freight is not None:
        discount = minimum_order_payable.limit_goods_discount(
            sum(shop_subtotals.values(), Decimal(0)), net_freight, discount,
            minimum_order_payable.voucher_minimum_for(payment_method),
            allow_partial=bool(terms and terms["allow_partial_discount"]),
        )
    if terms:
        if terms["funded_by"] != "SELLER" and not commercial_vouchers.funding_policy(db, voucher):
            raise HTTPException(409, "Nguồn tài trợ voucher đang chờ phê duyệt")
        commercial_vouchers.require_segment(db, voucher, terms, customer_id)
        if not defer_budget:
            commercial_vouchers.validate_budget(db, voucher.id, discount, terms["budget_vnd"])
    if commercial_cod.guarded():
        funding = commercial_vouchers.funding_policy(db, voucher)
        if funding and funding['platform_bps'] > 0:
            raise HTTPException(403, 'COD đợt mở này chỉ sử dụng voucher do Seller tài trợ.')
    return voucher, discount, eligible_subtotal, set(eligible), discount != nominal_discount


def _checkout_group_voucher(db, customer_id, code, shop_subtotals, *, lines, mixed_shop_id,
                            mixed_voucher_plan_id, fulfillment, net_freight, payment_method, lock=False):
    if mixed_voucher_plan_id:
        if mixed_shop_id is None or code is not None:
            raise HTTPException(422, 'Phiên voucher cần đúng nhóm và không kết hợp mã Shop của nhóm.')
        allocation = mixed_voucher_reservations.load_group(db, plan_id=mixed_voucher_plan_id, customer_id=customer_id,
            shop_id=mixed_shop_id, fulfillment=fulfillment, lines=lines, lock=lock)
        return (allocation.voucher, allocation.discount_vnd, allocation.eligible_line_ids,
                allocation, allocation.minimum_payable_adjusted)
    voucher, discount, _, eligible, adjusted = _price_checkout_voucher(
        db, customer_id, code, shop_subtotals, lines=lines, lock=lock, mixed_shop_id=mixed_shop_id,
        net_freight=net_freight, payment_method=payment_method)
    return voucher, discount, eligible, None, adjusted


def _checkout_total(subtotal: Decimal, freight: Decimal, discount: Decimal,
                    *, payment_method=None, initial_quote=False) -> Decimal:
    amounts = tuple(Decimal(value) for value in (subtotal, freight, discount))
    if any(not value.is_finite() for value in amounts):
        raise HTTPException(409, "CHECKOUT_TOTAL_INVALID")
    maximum = _ORDER_AMOUNT_MAX
    if settings.commercial_live:
        if any(not commercial_money.is_whole(value) for value in amounts):
            raise HTTPException(409, "CHECKOUT_TOTAL_INVALID")
        maximum = commercial_money.MAX_ORDER_AMOUNT
    total = subtotal + freight - discount
    if freight < 0 or not 0 <= discount <= subtotal <= maximum or not 0 <= total <= maximum:
        raise HTTPException(409, "CHECKOUT_TOTAL_INVALID")
    minimum_order_payable.require_minimum(total, minimum_order_payable.voucher_minimum_for(payment_method))
    if payment_method == "PAYOS" and not initial_quote:
        minimum_order_payable.require_exact_payos_pilot_amount(total)
    if not total:
        raise HTTPException(409, "CHECKOUT_TOTAL_INVALID")
    return total


def _checkout_discounts(db, customer_id, points, items, amounts, voucher_lines, voucher_discount,
                        *, lock=False, mixed_voucher=None):
    if commercial_cod.guarded() and points:
        raise HTTPException(403, 'Điểm thưởng chưa được mở sử dụng cho COD đợt này.')
    line_discounts = {}
    if mixed_voucher is not None:
        line_discounts = mixed_voucher.line_discounts
    elif voucher_discount:
        eligible = {line: amounts[line] for line in voucher_lines}
        line_discounts = commercial_money.allocate_discount(
            eligible.items(), sum(eligible.values()), voucher_discount, commercial_money.quantum())
    remaining = {item.id: (item.product.shop.id, amounts[item.id] - line_discounts.get(item.id, 0))
                 for item in items}
    commercial_cod.require_positive_parcels(remaining)
    return line_discounts, loyalty_checkout.price(db, customer_id, points, remaining, lock=lock)


def availability_for_variant(variant, delivery_date, db, quantity=1, *, strict=False, snapshot=None):
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1 or delivery_date is None:
        return False, None, None, "availability_unknown"
    raw_required_days = (variant.minimum_preorder_days, variant.preparation_time_days)
    if any(value is not None and (not isinstance(value, int) or value < 0) for value in raw_required_days):
        return False, None, None, "availability_unknown"
    required_days = max(variant.minimum_preorder_days or 0, variant.preparation_time_days or 0)
    earliest = _business_today() + timedelta(days=required_days)

    if delivery_date < earliest:
        return False, earliest, None, "preorder_window"

    availability_type = str(getattr(variant, "availability_type", "") or "").upper()
    if strict and availability_type in {"PRE_ORDER","MADE_TO_ORDER"} and any(value is None for value in raw_required_days):
        return False, earliest, None, "availability_unknown"
    if availability_type in {"IN_STOCK","SAME_DAY"}:
        from app.services.inventory_service import batch_sale_eligible, batch_sale_clause
        batch_count = (len(snapshot['batches'].get(variant.id, [])) if snapshot is not None else
                       db.scalar(select(func.count(InventoryBatch.id)).where(InventoryBatch.variant_id == variant.id)) or 0)
        if batch_count:
            batch_stock = (sum(row.available_quantity for row in snapshot['batches'].get(variant.id, [])
                               if batch_sale_eligible(row,variant,delivery_date,today=_business_today())) if snapshot is not None else
                           db.scalar(select(func.coalesce(func.sum(InventoryBatch.available_quantity), 0)).where(
                InventoryBatch.variant_id == variant.id,
                InventoryBatch.status == "ACTIVE",
                InventoryBatch.expires_at >= delivery_date,
                batch_sale_clause(variant,today=_business_today()),
            )) or 0)
            if batch_stock < quantity:
                return False, earliest, batch_stock, "stock"
        else:
            stock_quantity = 0 if availability_type=="SAME_DAY" else getattr(variant, "stock_quantity", None)
            if not isinstance(stock_quantity, int) or isinstance(stock_quantity, bool) or stock_quantity < 0:
                return False, earliest, None, "stock_unknown"
            if stock_quantity < quantity:
                return False, earliest, stock_quantity, "stock"
    elif (strict or settings.commercial_live) and availability_type not in {"PRE_ORDER","MADE_TO_ORDER"}:
        return False, earliest, None, "availability_unknown"

    cal = snapshot['calendars'].get((variant.id, delivery_date)) if snapshot is not None else db.scalar(
        select(AvailabilityCalendar).where(
            AvailabilityCalendar.variant_id == variant.id,
            AvailabilityCalendar.available_date == delivery_date,
        )
    )
    if cal:
        recorded_mode=getattr(cal,'sale_mode',None)
        if ((availability_type=='MADE_TO_ORDER' and recorded_mode!='MADE_TO_ORDER')
                or recorded_mode and recorded_mode!=availability_type):
            return False,earliest,0,'calendar_missing'
        if (not isinstance(cal.capacity, int) or isinstance(cal.capacity, bool) or cal.capacity < 0
                or not isinstance(cal.reserved_quantity, int) or isinstance(cal.reserved_quantity, bool)
                or cal.reserved_quantity < 0 or not isinstance(cal.is_closed, bool)):
            return False, earliest, None, "availability_unknown"
        remaining = max(cal.capacity - cal.reserved_quantity, 0)
        if cal.is_closed or remaining < quantity:
            return False, earliest, remaining, "capacity"
    elif availability_type in {"PRE_ORDER","MADE_TO_ORDER"} and (strict or settings.commercial_live or variant.daily_capacity is not None):
        # Preorders require an explicit business calendar even when a default
        # daily_capacity is configured; capacity cannot be asserted without the
        # date-specific reservation state.
        return False, earliest, 0, "calendar_missing"
    else:
        remaining = None

    return True, earliest, remaining, None

def _slot_minutes(slot: str):
    return int(slot[:2])*60+int(slot[3:5]), int(slot[6:8])*60+int(slot[9:11])

def _ensure_shop_delivery_slots(db, shop):
    """Install bootstrap defaults only for a shop with no slot configuration."""
    if db.scalar(select(func.count(DeliverySlot.id)).where(DeliverySlot.shop_id == shop.id)):
        return
    db.add_all(DeliverySlot(shop_id=shop.id, time_slot=slot, is_active=True) for slot in DEFAULT_DELIVERY_SLOTS)
    db.flush()

def _shop_slot_state(shop, delivery_date, slot, db, delivery_type="STANDARD", *, allow_bootstrap_defaults=False,
                     configuration=None, snapshot=None, reserved_delivery_id=None, as_of=None):
    try:
        start, _ = delivery_window(delivery_date, slot)
    except DeliveryValidationError:
        return False, 0, shop.hourly_delivery_capacity or 5, "invalid_slot"
    preparation = settings.delivery_preparation_minutes if settings.delivery_calendar_enabled else 0
    if start <= (as_of or datetime.now(timezone.utc)) + timedelta(minutes=preparation):
        return False, 0, shop.hourly_delivery_capacity or 5, "past_or_preparation"
    if settings.delivery_calendar_enabled:
        if ((shop.id, delivery_date) in snapshot['closures'] if snapshot is not None else db.get(ShopDeliveryClosure, (shop.id, delivery_date))):
            return False, 0, shop.hourly_delivery_capacity or 5, "shop_closed_date"
    if configuration is None:
        configured = db.scalar(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id, DeliverySlot.time_slot == slot))
        has_configuration = configured is not None or db.scalar(
            select(func.count(DeliverySlot.id)).where(DeliverySlot.shop_id == shop.id)) > 0
    else:
        configured = configuration.get(slot)
        has_configuration = bool(configuration)
    # Checkout already materializes defaults for shops without any configuration.
    # Preview those defaults without writing, while respecting explicit closures.
    if configured:
        configured_active = configured.is_active
        configured_capacity = configured.capacity
    else:
        configured_active = allow_bootstrap_defaults and not has_configuration and slot in DEFAULT_DELIVERY_SLOTS
        configured_capacity = None
    if not configured_active:
        return False, 0, configured_capacity or shop.hourly_delivery_capacity or 5, "slot_not_configured"
    try:
        validate_shop_delivery_hours(shop.opening_time, shop.closing_time, slot)
    except DeliveryValidationError as exc:
        return False, 0, shop.hourly_delivery_capacity or 5, exc.code.lower()
    delivery_type = "SCHEDULED" if delivery_type == "STANDARD" else delivery_type
    if delivery_type in {"SCHEDULED", "STANDARD"} and not shop.scheduled_enabled:
        return False, 0, shop.hourly_delivery_capacity or 5, "scheduled_disabled"
    if delivery_type == "FAST" and not shop.fast_enabled:
        return False, 0, shop.hourly_delivery_capacity or 5, "fast_disabled"
    if delivery_type == "EXPRESS" and not shop.express_enabled:
        return False, 0, shop.hourly_delivery_capacity or 5, "express_disabled"
    cap=int(configured_capacity or shop.hourly_delivery_capacity or 5)
    reservations = select(func.count(Delivery.id)).where(
        Delivery.shop_id == shop.id, Delivery.delivery_date == delivery_date,
        Delivery.status.notin_(["CANCELLED", "DELIVERED"]),
    )
    if reserved_delivery_id is not None:
        reservations = reservations.where(Delivery.id != reserved_delivery_id)
    reserved = (snapshot['reservations'].get((shop.id, delivery_date, slot), 0) if snapshot is not None else
                db.scalar(reservations.where(Delivery.time_slot == slot)) or 0)
    if delivery_type == "EXPRESS":
        express_reserved=(snapshot['express_reservations'].get((shop.id,delivery_date),0) if snapshot is not None else
                          db.scalar(reservations.where(Delivery.delivery_type == "EXPRESS")) or 0)
        if express_reserved >= int(shop.express_capacity or 5):
            return False, int(reserved), cap, "express_capacity_full"
    available = reserved < cap and (delivery_type != "EXPRESS" or express_reserved < int(shop.express_capacity or 5))
    return available, int(reserved), cap, ("full" if reserved >= cap else None)


def _commercial_slots(db, delivery_date, delivery_type, items, shops, suggest_next):
    result = {"delivery_date": delivery_date, "slots": [], "server_time": datetime.now(timezone.utc),
              "timezone": "Asia/Ho_Chi_Minh", "next_available": None}
    if not settings.delivery_calendar_enabled:
        return {**result, "reason": "CALENDAR_DISABLED"}
    if not shops:
        return {**result, "reason": "CART_EMPTY"}
    config = {shop_id: {} for shop_id in shops}
    for row in db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id.in_(shops))):
        config[row.shop_id][row.time_slot] = row
    slots = sorted({slot for shop_id, rows in config.items()
                    for slot in ([row.time_slot for row in rows.values() if row.is_active]
                                 if rows else DEFAULT_DELIVERY_SLOTS)}, key=lambda item: _slot_minutes(item)[0])
    if not slots:
        return {**result, "reason": "NO_ACTIVE_SLOTS"}

    variants = {}
    quantities = defaultdict(int)
    permanent_reasons = {}
    for item in items:
        shop = item.product.shop if item.product else None
        if not shop or not item.variant:
            return {**result, "reason": "products_unavailable_on_date"}
        try:
            validate_commerce_status(shop, item.product, item.variant)
        except DeliveryValidationError as exc:
            permanent_reasons[shop.id] = exc.code.lower()
        quantities[item.variant.id] += item.quantity
        variants[item.variant.id] = (item.variant, shop.id)

    def day_slots(day):
        blocked = permanent_reasons.copy()
        for variant_id, (variant, shop_id) in variants.items():
            ok, _, _, reason = availability_for_variant(variant, day, db, quantities[variant_id])
            if not ok:
                blocked.setdefault(shop_id, reason)
        snapshot = {"closures": {(row.shop_id, day) for row in db.scalars(select(ShopDeliveryClosure).where(
                        ShopDeliveryClosure.shop_id.in_(shops), ShopDeliveryClosure.date == day))},
                    "reservations": defaultdict(int), "express_reservations": defaultdict(int)}
        reservations = db.execute(select(Delivery.shop_id, Delivery.time_slot, Delivery.delivery_type,
                                         func.count(Delivery.id)).where(
            Delivery.shop_id.in_(shops), Delivery.delivery_date == day, Delivery.status.notin_(["CANCELLED", "DELIVERED"])
        ).group_by(Delivery.shop_id, Delivery.time_slot, Delivery.delivery_type))
        for shop_id, slot, mode, count in reservations:
            snapshot["reservations"][shop_id, day, slot] += count
            if mode == "EXPRESS":
                snapshot["express_reservations"][shop_id, day] += count
        preparation = timedelta(minutes=settings.delivery_preparation_minutes)
        for slot in slots:
            states = []
            for shop_id, shop in shops.items():
                ok, reserved, capacity, reason = _shop_slot_state(
                    shop, day, slot, db, delivery_type, allow_bootstrap_defaults=True, configuration=config[shop_id],
                    snapshot=snapshot, as_of=result["server_time"],
                )
                remaining = capacity - reserved
                if delivery_type == "EXPRESS":
                    express_remaining = int(shop.express_capacity or 5) - snapshot["express_reservations"][shop_id, day]
                    remaining = min(remaining, express_remaining)
                states.append({"shop_id": shop_id, "shop_name": shop.name, "available": ok and shop_id not in blocked,
                               "reserved": reserved, "capacity": capacity, "reason": reason or blocked.get(shop_id),
                               "remaining_capacity": max(0, remaining) if ok and shop_id not in blocked else 0,
                               "inventory_reason": blocked.get(shop_id)})
            available = all(row["available"] for row in states)
            starts, ends = delivery_window(day, slot)
            yield {"slot": slot, "available": available, "shops": states, "starts_at_utc": starts,
                   "ends_at_utc": ends, "order_cutoff_utc": starts - preparation, "timezone": "Asia/Ho_Chi_Minh",
                   "remaining_capacity": min(row["remaining_capacity"] for row in states) if available else 0}

    result["slots"] = list(day_slots(delivery_date))
    if suggest_next and not permanent_reasons and not any(row["available"] for row in result["slots"]):
        for offset in range(1, 8):
            day = delivery_date + timedelta(days=offset)
            candidate = next((row["slot"] for row in day_slots(day) if row["available"]), None)
            if candidate:
                result["next_available"] = {"delivery_date": day, "slot": candidate}
                break
    return result


@router.get("/delivery-slots")
def delivery_slots(delivery_date: date, cart_item_ids: str | None = None, delivery_type: str = "STANDARD",
                   user: User=Depends(current_user), db: Session=Depends(get_db), suggest_next: bool = False):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể xem khung giờ giao hàng")
    delivery_type = delivery_type.upper()
    if delivery_type not in {"STANDARD", "SCHEDULED", "FAST", "EXPRESS"}:
        raise HTTPException(400, "Unsupported delivery type")
    if delivery_date < _business_today() or (suggest_next and delivery_date > date.max - timedelta(days=7)):
        raise HTTPException(400, "Ngày giao không hợp lệ.")
    if settings.commercial_live:
        items, shops = _quote_cart(db, user.id, _parse_cart_item_ids(cart_item_ids))
        return {**_commercial_slots(db, delivery_date, delivery_type, items, shops, suggest_next),
                "checkout_allowed": settings.commercial_checkout_available_for(user.id)}
    cart=db.scalar(select(Cart).options(selectinload(Cart.items).selectinload(CartItem.product).selectinload(Product.shop)).where(Cart.user_id==user.id))
    # Availability is judged per selected cart line: deferred items must not
    # mark slots full for the subset being checked out now.
    wanted=_parse_cart_item_ids(cart_item_ids)
    cart_items=[ci for ci in (cart.items if cart else []) if ci.id in wanted] if wanted is not None else list(cart.items if cart else [])
    shops=[]
    seen=set()
    for ci in cart_items:
        shop=ci.product.shop if ci.product else None
        if shop and shop.id not in seen:
            seen.add(shop.id); shops.append(shop)
    available_slots = sorted({row.time_slot for shop in shops for row in db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id, DeliverySlot.is_active.is_(True))).all()} | {slot for shop in shops if not db.scalar(select(func.count(DeliverySlot.id)).where(DeliverySlot.shop_id == shop.id)) for slot in DEFAULT_DELIVERY_SLOTS}, key=lambda value: _slot_minutes(value)[0])
    result=[]
    for slot in available_slots:
        states = [_shop_slot_state(shop, delivery_date, slot, db, delivery_type, allow_bootstrap_defaults=True) for shop in shops]
        available=all(x[0] for x in states) if states else True
        remaining=min((x[2]-x[1] for x in states), default=0)
        result.append({"slot":slot,"available":available,"remaining_capacity":remaining,"shops":[{"shop_id":shop.id,"shop_name":shop.name,"available":st[0],"reserved":st[1],"capacity":st[2],"reason":st[3]} for shop,st in zip(shops,states)]})
    if settings.delivery_calendar_enabled:
        preparation_failed = {
            ci.product.shop_id for ci in cart_items
            if ci.product and (not ci.variant or not availability_for_variant(ci.variant, delivery_date, db, ci.quantity)[0])
        }
        for item in result:
            starts, ends = delivery_window(delivery_date, item["slot"])
            item.update(starts_at_utc=starts, ends_at_utc=ends, timezone="Asia/Ho_Chi_Minh")
            for state in item["shops"]:
                if state["available"] and state["shop_id"] in preparation_failed:
                    state.update(available=False, reason="products_unavailable_on_date")
            item["available"] = bool(shops) and all(state["available"] for state in item["shops"])
    return {"delivery_date": delivery_date, "slots": result, "server_time": datetime.now(timezone.utc)}

@router.get("/admin/routing-locations/{kind}/{subject_id}")
def admin_routing_location(kind: Literal["shop", "customer-address"], subject_id: int,
                           user: User = Depends(current_user), db: Session = Depends(get_db)):
    return review_location(db, user, kind, subject_id)


@router.get("/admin/routing-locations/pending")
def admin_pending_routing_locations(limit: Annotated[int, Query(ge=1, le=100)] = 50,
                                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    if not settings.commercial_live:
        return {"items": [], "count": 0}
    pending = []
    batch_size = max(100, limit)
    for kind, model in (("shop", Shop), ("customer-address", CustomerAddress)):
        kind_pending = []
        offset = 0
        while len(kind_pending) < limit:
            rows = db.execute(
                select(model, RoutingLocationApproval)
                .outerjoin(RoutingLocationApproval, and_(
                    RoutingLocationApproval.kind == kind,
                    RoutingLocationApproval.subject_id == model.id,
                ))
                .order_by(model.id.desc()).offset(offset).limit(batch_size)
            ).all()
            if not rows:
                break
            offset += len(rows)
            for row, approval in rows:
                fingerprint = location_fingerprint(kind, row)
                if not fingerprint or (approval and approval.fingerprint == fingerprint):
                    continue
                kind_pending.append({
                    "kind": kind, "id": row.id, "address": row.address, "city": row.city,
                    "district": row.district, "latitude": row.latitude, "longitude": row.longitude,
                    "updated_at": getattr(row, "updated_at", None) or getattr(row, "location_updated_at", None),
                    "review_required": True,
                })
                if len(kind_pending) >= limit:
                    break
        pending.extend(kind_pending)

    def recency(item):
        value = item["updated_at"]
        if value is None:
            return float(item["id"])
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()

    pending.sort(key=recency, reverse=True)
    result = pending[:limit]
    return {"items": result, "count": len(result)}


@router.put("/admin/routing-locations/{kind}/{subject_id}")
def admin_review_routing_location(
    kind: Literal["shop", "customer-address"], subject_id: int,
    fingerprint: Annotated[str, Body(min_length=64, max_length=64)],
    evidence_reference: Annotated[str, Body(min_length=5, max_length=255)],
    user: User = Depends(current_user), db: Session = Depends(get_db),
):
    _acquire_sqlite_write_lock(db, "Another location review is being processed")
    return review_location(db, user, kind, subject_id, confirmation=(fingerprint, evidence_reference))


@router.delete("/admin/routing-locations/{kind}/{subject_id}")
def admin_revoke_routing_location(kind: Literal["shop", "customer-address"], subject_id: int,
                                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    _acquire_sqlite_write_lock(db, "Another location review is being processed")
    return review_location(db, user, kind, subject_id, revoke=True)


@router.put("/admin/delivery-jobs/{job_id}/legacy-routing-attestation")
def admin_attest_legacy_routing(
    job_id: int,
    address_id: Annotated[int, Body(gt=0)],
    pickup_fingerprint: Annotated[str, Body(min_length=64, max_length=64)],
    evidence_reference: Annotated[str, Body(min_length=5, max_length=255)],
    user: User = Depends(current_user), db: Session = Depends(get_db),
):
    _acquire_sqlite_write_lock(db, "Another location review is being processed")
    return attest_legacy_location(db, user, job_id, address_id, pickup_fingerprint, evidence_reference)


def _quote_address(db, customer_id, address_id):
    if address_id is None:
        return None
    address = db.scalar(select(CustomerAddress).where(
        CustomerAddress.id == address_id, CustomerAddress.customer_id == customer_id
    ))
    if address is None:
        raise HTTPException(404, "Không tìm thấy địa chỉ nhận hàng")
    return address


def _quote_cart(db, customer_id, wanted, *, strict_selection=True):
    cart = db.scalar(select(Cart).options(
        selectinload(Cart.items).selectinload(CartItem.product).selectinload(Product.shop),
        selectinload(Cart.items).selectinload(CartItem.variant),
    ).where(Cart.user_id == customer_id))
    items = [item for item in (cart.items if cart else []) if wanted is None or item.id in wanted]
    if strict_selection and wanted is not None and set(wanted) != {item.id for item in items}:
        raise HTTPException(400, "Có sản phẩm đã chọn không còn trong giỏ hàng")
    shops = {item.product.shop.id: item.product.shop for item in items if item.product and item.product.shop}
    return items, shops


def _routing_points(db, address, shops):
    destination = approval_revision(db, "customer-address", address)
    pickups = {shop_id: approval_revision(db, "shop", shop) for shop_id, shop in shops.items()}
    points = {}
    if destination:
        points = {
            shop_id: (shop.latitude, shop.longitude, address.latitude, address.longitude)
            for shop_id, shop in shops.items() if pickups[shop_id]
        }
    return destination, pickups, points


def _fetch_road_estimates(db, points, delivery_date, time_slot, *, academic_preview=False):
    try:
        departure = _slot_departure(delivery_date, normalize_slot(time_slot))
    except DeliveryValidationError as exc:
        raise HTTPException(400, exc.message)
    if academic_preview:
        return _fetch_road_points(db, points, departure, academic_preview=True)
    return _fetch_road_points(db, points, departure)


def _fetch_road_points(db, points, departure=None, *, academic_preview=False):
    # Close the auth/request read transaction before provider timeouts or retries.
    # Only scalars cross this boundary. The caller rereads and verifies them.
    db.rollback()
    estimates, failures = {}, {}
    for shop_id, coordinates in points.items():
        try:
            if academic_preview:
                estimates[shop_id] = _road_estimate(coordinates, departure, academic_preview=True)
            else:
                estimates[shop_id] = _road_estimate(coordinates, departure)
        except RoadDistanceError as exc:
            failures[shop_id] = exc.code
    return estimates, failures


def _parcel_fee(tariff, distance, pricing, items, profiles):
    quote = quote_delivery_fee(tariff, distance)
    packing = None
    if pricing:
        packing_tariff = "EXPRESS" if settings.commercial_live else tariff
        packing = parcel_metrics(pricing, packing_tariff, items, profiles)
        if settings.commercial_live and tariff == "STANDARD":
            express = quote_delivery_fee("EXPRESS", distance).fee_vnd + packing["parcel_surcharge_vnd"]
            standard = (Decimal(express) * Decimal("0.60")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            packing["parcel_surcharge_vnd"] = int(standard) - quote.fee_vnd
    return quote, packing, quote.fee_vnd + (packing["parcel_surcharge_vnd"] if packing else 0)


def limited_payos_route_probe(db, order, approval):
    """Refresh the road quote before locking the order and stock for issuance."""
    address = _quote_address(db, order.customer_id, approval.address_id)
    shop = db.get(Shop, approval.shop_id, populate_existing=True)
    if not shop or not address or settings.road_distance_provider.strip().casefold() != "vietmap":
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    revisions = _routing_points(db, address, {shop.id: shop})
    if approval.shop_id not in revisions[2]:
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    estimates, _ = _fetch_road_estimates(db, revisions[2], approval.delivery_date, approval.time_slot)
    if approval.shop_id not in estimates:
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    return revisions[:2], estimates[approval.shop_id]


def require_limited_payos_current_quote(db, order, approval, route_probe):
    from app.services.inventory_service import reserved_item_available
    from app.services.routing_location_service import verified_payos_route

    parcel, = order.seller_orders
    item, = order.items
    delivery = parcel.delivery
    proof = payos_routing_quote(db, order.id)
    revisions, (distance, eta) = route_probe
    if (not delivery or not proof or proof["address_id"] != approval.address_id
            or revisions != (proof["destination_revision"], {approval.shop_id: proof["pickup_revision"]})
            or not verified_payos_route(db, delivery, proof)):
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    shop = db.get(Shop, approval.shop_id, populate_existing=True)
    product = db.get(Product, item.product_id, with_for_update={"read": True}, populate_existing=True)
    variant = db.get(ProductVariant, item.variant_id, with_for_update={"read": True}, populate_existing=True)
    if (not shop or not product or not variant or product.shop_id != shop.id or variant.product_id != product.id
            or variant.shipping_method == "EXTERNAL" or snapshot_distance_km(distance) != delivery.distance_km
            or _route_mode_reason(shop, approval.delivery_type, distance)
            or _route_window_reason(approval.delivery_type, eta, approval.delivery_date, approval.time_slot)
            or not check_zone_eligibility(shop.id, distance, db)[0]
            or not _shop_slot_state(shop, approval.delivery_date, approval.time_slot, db, approval.delivery_type,
                                    reserved_delivery_id=delivery.id)[0]
            or not reserved_item_available(db, item, variant, approval.delivery_date)):
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    try:
        validate_commerce_status(shop, product, variant)
        goods = commercial_money.round_amount(variant.price, commercial_money.quantum())
        _, packing, freight = _parcel_fee(approval.delivery_type, distance, settings.parcel_pricing,
                                         [item], shipping_profiles(db, [item]))
    except (DeliveryTariffError, DeliveryValidationError):
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED) from None
    snapshot = db.get(DeliveryPackingSnapshot, delivery.id)
    if (snapshot.details if snapshot else None) != packing:
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    limited_payos.require_totals(approval, goods, freight, goods + freight)


def _estimate_inputs(db, customer_id, address_id, wanted):
    address = _quote_address(db, customer_id, address_id)
    items, shops = _quote_cart(db, customer_id, wanted)
    pickup_revisions = {shop_id: approval_revision(db, "shop", shop) for shop_id, shop in shops.items()}
    valid_destination = location_fingerprint("customer-address", address)
    points = {
        shop_id: (shop.latitude, shop.longitude, address.latitude, address.longitude)
        for shop_id, shop in shops.items() if valid_destination and pickup_revisions[shop_id]
    }
    signature = (valid_destination, approval_revision(db, "customer-address", address), pickup_revisions,
                 sorted((item.id, item.variant_id, item.quantity) for item in items))
    return address, items, shops, points, signature


@router.get("/delivery-estimate")
def delivery_estimate(address_id: Annotated[int, Query(gt=0)], cart_item_ids: str | None = None,
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.commercial_live:
        raise HTTPException(404, "Delivery estimate unavailable")
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể xem phí giao hàng")
    if settings.road_distance_provider != "vietmap":
        return {"reason": "ROUTING_NOT_CONFIGURED", "shops": [], "fees": {}}
    customer_id = user.id
    wanted = _parse_cart_item_ids(cart_item_ids)
    address, items, shops, points, signature = _estimate_inputs(db, customer_id, address_id, wanted)
    if not items or not shops:
        return {"reason": "CART_EMPTY", "shops": [], "fees": {}}
    if not signature[0]:
        return {"reason": "DESTINATION_COORDINATES_MISSING", "shops": [], "fees": {}}
    if settings.self_hosted_academic:
        estimates, failures = _fetch_road_points(db, points, academic_preview=True)
    else:
        estimates, failures = _fetch_road_points(db, points)
    address, items, shops, _, current = _estimate_inputs(db, customer_id, address_id, wanted)
    if current != signature:
        raise HTTPException(409, "DELIVERY_QUOTE_CHANGED")
    pricing = settings.parcel_pricing
    profiles = shipping_profiles(db, items) if pricing else {}
    details = []
    for shop_id, shop in shops.items():
        row = {"shop_id": shop_id, "shop_name": shop.name, "fees": {}}
        details.append(row)
        if not signature[2][shop_id]:
            row["reason"] = "PICKUP_UNVERIFIED"
            continue
        if shop_id in failures:
            row["reason"] = failures[shop_id]
            continue
        distance, eta = estimates[shop_id]
        allowed, _, reason = check_zone_eligibility(shop_id, distance, db)
        if address.city and shop.city and _norm_text(address.city) != _norm_text(shop.city):
            row["reason"] = "SHOP_CITY_UNSUPPORTED"
            continue
        if not allowed:
            row["reason"] = reason
            continue
        row.update(distance_km=snapshot_distance_km(distance), estimated_minutes=eta, distance_source="ROAD")
        parcel = [item for item in items if item.product.shop_id == shop_id]
        try:
            for mode in ("EXPRESS", "STANDARD"):
                row["fees"][mode] = _parcel_fee(mode, distance, pricing, parcel, profiles)[2]
        except DeliveryTariffError as exc:
            row.update(reason=exc.code, fees={})
    totals = {mode: sum(row["fees"][mode] for row in details) for mode in ("EXPRESS", "STANDARD")} if (
        all(row["fees"] for row in details) and all(item.product and item.product.shop and item.variant for item in items)
    ) else {}
    return {"reason": next((row["reason"] for row in details if row.get("reason")), None),
            "destination_verified": bool(signature[1]), "fees": totals, "shops": details}


def _route_mode_reason(shop, delivery_type, distance):
    if not settings.commercial_live or delivery_type not in {"EXPRESS", "FAST"}:
        return None
    radius = shop.express_radius_km if shop.express_radius_km is not None else shop.delivery_radius_km
    return "EXPRESS_OUTSIDE_RADIUS" if radius is not None and distance > radius else None


def _route_window_reason(delivery_type, eta, delivery_date, slot):
    if not settings.commercial_live or eta is None:
        return None
    travel_time = timedelta(minutes=eta)
    if delivery_type in {"EXPRESS", "FAST"} and travel_time > DELIVERY_SLA:
        return "ROUTE_EXCEEDS_EXPRESS_SLA"
    _, end = delivery_window(delivery_date, slot)
    if datetime.now(timezone.utc) + travel_time > end:
        return "ROUTE_CANNOT_MEET_WINDOW"
    return None


@router.get("/delivery-quote")
def delivery_quote(
    delivery_type: str = "STANDARD",
    delivery_date: date | None = None,
    time_slot: str = "17:00-18:00",
    shipping_city: str | None = None,
    shipping_district: str | None = None,
    address_id: int | None = None,
    latitude: Decimal | None = None,
    longitude: Decimal | None = None,
    distance_km: Decimal | None = None,
    cart_item_ids: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    voucher_code: str | None = None,
    loyalty_points: int = 0,
    mixed_shop_id: Annotated[int | None, Query(gt=0, le=2_147_483_647)] = None,
    mixed_voucher_plan_id: Annotated[MixedVoucherPlanId | None, Query()] = None,
    shipping_voucher_hold_id: Annotated[MixedVoucherPlanId | None, Query()] = None,
    platform_voucher_code: Annotated[str | None, Query(min_length=3, max_length=40)] = None,
    payment_method: Literal["COD", "WALLET", "PAYOS", "DEMO", "QR_BANKING"] | None = None,
):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể xem phí giao hàng")
    customer_id = user.id
    live_payos_quote = payment_method == "PAYOS" and limited_payos.configured()
    if live_payos_quote:
        if not payos_checkout_available(db, customer_id):
            raise HTTPException(403, "PAYOS_PILOT_CHECKOUT_CLOSED")
        limited_payos.require_unsubsidized(voucher_code, platform_voucher_code, shipping_voucher_hold_id,
                                          mixed_shop_id, mixed_voucher_plan_id, loyalty_points)
    saved_address = _quote_address(db, customer_id, address_id)
    if saved_address:
        latitude, longitude = saved_address.latitude, saved_address.longitude
        shipping_city, shipping_district = saved_address.city, saved_address.district
    live_routing = settings.road_distance_provider.strip().casefold() == "vietmap"
    requested_type = delivery_type.upper()
    if live_payos_quote and not live_routing:
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    # SCHEDULED is a legacy delivery-mode alias; it uses the Standard tariff.
    tariff_type = "STANDARD" if requested_type in {"STANDARD", "SCHEDULED"} else "EXPRESS" if requested_type in {"FAST", "EXPRESS"} else requested_type
    if tariff_type not in {"STANDARD", "EXPRESS"}:
        raise HTTPException(400, "Unsupported delivery_type")
    delivery_date = delivery_date or _business_today()
    if delivery_date < _business_today():
        raise HTTPException(400, "Delivery date cannot be in the past")
    try:
        time_slot = normalize_slot(time_slot)
    except DeliveryValidationError as exc:
        raise HTTPException(400, exc.message) from exc
    if settings.delivery_calendar_enabled:
        slot_starts, _ = delivery_window(delivery_date, time_slot)
        if slot_starts <= datetime.now(timezone.utc) + timedelta(minutes=settings.delivery_preparation_minutes):
            raise HTTPException(409, "Khung giờ đã qua hoặc không đủ thời gian chuẩn bị.")
    # Only the shops of the cart lines being checked out matter — a deferred
    # item from another shop must not block or inflate this quote.
    wanted = _parse_cart_item_ids(cart_item_ids)
    if mixed_voucher_plan_id and (mixed_shop_id is None or voucher_code is not None):
        raise HTTPException(422, 'Phiên voucher cần đúng nhóm và không kết hợp mã Shop của nhóm.')
    if platform_voucher_code and not (shipping_voucher_hold_id and voucher_code):
        raise HTTPException(422, 'Chọn đủ mã Shop và voucher cước cho tổ hợp nội thành.')
    if shipping_voucher_hold_id and (mixed_shop_id is None or payment_method not in {"COD", "PAYOS"} or saved_address is None or loyalty_points):
        raise HTTPException(422, 'Chọn nhóm nội thành và địa chỉ đã lưu. Tổ hợp này chưa hỗ trợ điểm thưởng.')
    _require_mixed_checkout(mixed_shop_id, customer_id, wanted)
    cart_items, shops = _quote_cart(db, customer_id, wanted)
    _require_mixed_shop(mixed_shop_id, shops)
    pilot_approval = None
    if live_payos_quote:
        pilot_approval = limited_payos.require_terms(
            cart_items, address_id=address_id, delivery_type=requested_type, delivery_date=delivery_date, time_slot=time_slot,
        )
    if mixed_shop_id is not None and any(item.variant.shipping_method == "EXTERNAL" for item in cart_items):
        raise HTTPException(409, "Nhóm giao nội thành chứa SKU chỉ giao qua hãng.")
    tariff_configured = True
    tariff_version = "EXPRESS-OWNER-SUPPLIED-V1" if tariff_type == "EXPRESS" else "STANDARD-60-PERCENT-EXPRESS-V1"
    if not shops:
        return {
            "delivery_type": requested_type,
            "tariff_type": tariff_type,
            "delivery_date": delivery_date,
            "time_slot": time_slot,
            "tariff_status": "CONFIGURED" if tariff_configured else "UNCONFIGURED",
            "tariff_version": tariff_version,
            "eligible": False,
            "availability": False,
            "reason": "CART_EMPTY",
            "tariff_configured": tariff_configured,
            "road_distance_status": "NOT_REQUESTED",
            "distance_km": None,
            "distance_source": None,
            "rounded_distance_km": None,
            "estimated_minutes": None,
            "fee": None,
            "total_fee": None,
            "shops": [],
        }
    # Fail closed if the customer provides no coordinates or saved address.
    if latitude is None and longitude is None and address_id is None:
        raise HTTPException(
            422,
            "Cannot compute delivery fee: customer coordinates missing. Please provide coordinates or select a saved address.",
        )
    # Client-supplied distance is retained in the query for old clients but is
    # deliberately ignored for eligibility and pricing. Road distances come
    # from the configured backend provider.
    if live_routing:
        snapshot = _routing_points(db, saved_address, shops)
        destination_revision, pickup_revisions, points = snapshot
        if settings.self_hosted_academic:
            estimates, failures = _fetch_road_estimates(db, points, delivery_date, time_slot, academic_preview=True)
        else:
            estimates, failures = _fetch_road_estimates(db, points, delivery_date, time_slot)
        saved_address = _quote_address(db, customer_id, address_id)
        cart_items, shops = _quote_cart(db, customer_id, wanted)
        if _routing_points(db, saved_address, shops) != snapshot:
            raise HTTPException(409, "DELIVERY_QUOTE_CHANGED")
        if saved_address:
            latitude, longitude = saved_address.latitude, saved_address.longitude
            shipping_city = saved_address.city
    pricing = settings.parcel_pricing
    profiles = shipping_profiles(db, cart_items) if pricing else {}
    details = []
    for shop in shops.values():
        reason = None
        road_distance = None
        distance_status = "LOCATION_UNAVAILABLE"
        estimated_minutes = None
        if live_routing and not destination_revision:
            distance_status = "DESTINATION_UNVERIFIED"
        elif live_routing and not pickup_revisions[shop.id]:
            distance_status = "PICKUP_UNVERIFIED"
        elif live_routing:
            road_distance, estimated_minutes = estimates.get(shop.id, (None, None))
            distance_status = failures.get(shop.id, _distance_source())
        elif (latitude is not None and longitude is not None
                and shop.latitude is not None and shop.longitude is not None):
            try:
                road_distance, estimated_minutes = _shop_road_estimate(shop, latitude, longitude)
                distance_status = _distance_source()
            except RoadDistanceError as exc:
                distance_status = exc.code
        zone_eligible, matched_zone, zone_reason = check_zone_eligibility(shop.id, road_distance, db)
        if shipping_city and shop.city and _norm_text(shipping_city) != _norm_text(shop.city):
            reason = "SHOP_CITY_UNSUPPORTED"
        if road_distance is None:
            reason = reason or distance_status
        elif not zone_eligible:
            reason = reason or zone_reason
        elif requested_type == "EXPRESS" and not shop.express_enabled:
            reason = reason or "EXPRESS_DISABLED"
        elif requested_type == "FAST" and not shop.fast_enabled:
            reason = reason or "FAST_DISABLED"
        elif live_routing:
            reason = reason or _route_mode_reason(shop, requested_type, road_distance)
        available, reserved, capacity, slot_reason = _shop_slot_state(
            shop, delivery_date, time_slot, db, requested_type, allow_bootstrap_defaults=True
        )
        if not available and reason is None:
            reason = slot_reason or "CAPACITY_FULL"
        if live_routing and reason is None:
            reason = _route_window_reason(requested_type, estimated_minutes, delivery_date, time_slot)
        if settings.delivery_calendar_enabled and reason is None:
            if any((not item.variant or not availability_for_variant(item.variant, delivery_date, db, item.quantity)[0])
                   for item in cart_items if item.product.shop_id == shop.id):
                reason = "products_unavailable_on_date"
        tariff_quote = None
        packing = None
        parcel_fee = None
        if road_distance is not None and reason is None:
            try:
                tariff_quote, packing, parcel_fee = _parcel_fee(tariff_type, road_distance, pricing, [
                    item for item in cart_items if item.product.shop_id == shop.id
                ], profiles)
            except DeliveryTariffError as exc:
                reason = exc.code
        elif reason is None:
            reason = distance_status

        shop_eligible = available and reason is None and tariff_quote is not None
        details.append({
            "shop_id": shop.id,
            "shop_name": shop.name,
            "eligible": shop_eligible,
            "availability": available,
            "reason": reason,
            "location_status": "AVAILABLE" if road_distance is not None else distance_status,
            "road_distance_status": distance_status,
            "distance_source": _distance_source() if road_distance is not None else None,
            "distance_km": snapshot_distance_km(road_distance) if road_distance is not None else None,
            "rounded_distance_km": tariff_quote.rounded_distance_km if tariff_quote else None,
            "estimated_minutes": estimated_minutes,
            "delivery_type": requested_type,
            "tariff_type": tariff_type,
            "tariff_status": "CONFIGURED",
            "tariff_version": tariff_quote.tariff_version if tariff_quote else None,
            "zone_name": matched_zone.zone_name if matched_zone else None,
            "zone_radius_km": matched_zone.radius_km if matched_zone else None,
            "pricing_modifier": matched_zone.pricing_modifier if matched_zone else None,
            "radius_km": matched_zone.radius_km if matched_zone else ((shop.express_radius_km if shop.express_radius_km is not None else shop.delivery_radius_km) if tariff_type == "EXPRESS" else shop.delivery_radius_km),
            "reserved": reserved,
            "capacity": capacity,
            "packing": packing,
            "fee": parcel_fee if shop_eligible else None,
        })
    eligible = all(row["eligible"] for row in details) and all(
        ci.product and ci.product.shop and ci.variant for ci in cart_items
    )
    known_distances = [row["distance_km"] for row in details if row["distance_km"] is not None]
    known_etas = [x["estimated_minutes"] for x in details if x["estimated_minutes"] is not None]
    fee_values = [row["fee"] for row in details]
    total_fee = sum(fee_values) if eligible else None
    original_fee = total_fee
    subtotal = discount = total = None
    voucher = None
    local_freight = stack = None
    voucher_adjusted = False
    redemption = loyalty_checkout.Redemption()
    if eligible:
        shop_subtotals = defaultdict(Decimal)
        line_amounts = {}
        for item in cart_items:
            line_amounts[item.id] = _checkout_line(db, item)[2]
            shop_subtotals[item.product.shop.id] += line_amounts[item.id]
        subtotal = sum(shop_subtotals.values(), Decimal("0"))
        lines = [(item, line_amounts[item.id]) for item in cart_items]
        if shipping_voucher_hold_id:
            if not local_goods_vouchers.available(db):
                raise HTTPException(409, 'Chưa mở voucher cước COD nội thành trên TEST.')
            local_freight = local_shipping_vouchers.allocation(
                db, hold_id=shipping_voucher_hold_id, customer_id=customer_id, shop_id=mixed_shop_id,
                lines=cart_items, gross_goods=subtotal, gross_fee=original_fee, city=saved_address.city,
                service_date=delivery_date, payment_method=payment_method)
            total_fee = Decimal(local_freight['customer_shipping_vnd'])
            details[0]['fee'] = total_fee
        if platform_voucher_code:
            stack = local_goods_vouchers.price(
                db, customer_id, mixed_shop_id, voucher_code, platform_voucher_code, shop_subtotals,
                lines, total_fee, _price_checkout_voucher, payment_method=payment_method)
            voucher, primary_discount, _, voucher_line_ids, _ = stack.primary
            discount, voucher_adjusted = primary_discount + stack.shop_discount, stack.adjusted
            mixed_voucher = None
        else:
            voucher, primary_discount, voucher_line_ids, mixed_voucher, voucher_adjusted = _checkout_group_voucher(
                db, customer_id, voucher_code, shop_subtotals, lines=lines,
                mixed_shop_id=mixed_shop_id, mixed_voucher_plan_id=mixed_voucher_plan_id, fulfillment='INTERNAL',
                net_freight=total_fee, payment_method=payment_method)
            discount = primary_discount
        priced_amounts = {item.id: gross - (stack.shop_lines.get(item.id, 0) if stack else 0) for item, gross in lines}
        _, redemption = _checkout_discounts(db, customer_id, loyalty_points, cart_items, priced_amounts,
                                           voucher_line_ids, primary_discount, mixed_voucher=mixed_voucher)
        if local_freight and subtotal - discount <= 0:
            raise HTTPException(409, 'COD nội thành cần số tiền hàng thực thu dương cho mỗi kiện.')
        initial_quote = not (voucher_code or mixed_voucher_plan_id or shipping_voucher_hold_id or loyalty_points)
        total = _checkout_total(subtotal, total_fee, discount + redemption.discount,
                                payment_method=payment_method, initial_quote=initial_quote)
    if payment_method == "PAYOS":
        from app.services import payos_orders
        if payos_orders.isolated_pilot_enabled():
            payos_orders.require_pilot_skus(item.variant_id for item in cart_items)
            if payos_orders.pilot_slot_used(db):
                raise HTTPException(409, "PAYOS_PILOT_SLOT_USED")
    pilot_amount = minimum_order_payable.exact_payos_pilot_amount() if payment_method == "PAYOS" else None
    pilot_amount_conflict = eligible and pilot_amount is not None and total != pilot_amount
    if eligible and pilot_approval:
        limited_payos.require_route_revisions(pilot_approval, destination_revision, pickup_revisions)
        limited_payos.require_totals(pilot_approval, subtotal, total_fee, total)
    quote_token = quote_id = quote_expires_at = mixed_voucher_proof = shipping_voucher_proof = None
    if eligible and (live_routing or settings.delivery_calendar_enabled or pricing or mixed_shop_id is not None):
        voucher_policy = commercial_vouchers.funding_policy(db, voucher)
        loyalty_policy = redemption.policy
        digest = delivery_quote_digest(
            customer_id, address_id, (latitude, longitude), requested_type, delivery_date, time_slot,
            cart_items, {row["shop_id"]: row["fee"] for row in details},
            location_revisions=(destination_revision, *(pickup_revisions[key] for key in sorted(pickup_revisions))) if live_routing else (),
            parcel_distances={row["shop_id"]: row["distance_km"] for row in details},
            subtotal=subtotal, voucher_code=voucher.code if voucher else None, discount=discount,
            packing={row["shop_id"]: row["packing"] for row in details} if pricing else None,
            line_amounts=line_amounts,
            voucher_line_ids=voucher_line_ids,
            voucher_funding_id=voucher_policy["id"] if voucher_policy else None,
            loyalty_policy_id=loyalty_policy.id if loyalty_policy else None,
            loyalty_points=redemption.points, loyalty_rate=redemption.rate,
            mixed_shop_id=mixed_shop_id,
            mixed_voucher_plan_id=mixed_voucher_plan_id,
            local_voucher_terms=_local_quote_voucher_terms(local_freight, stack),
        )
        quote_id = uuid4().hex
        quote_expires_at = datetime.now(timezone.utc).replace(microsecond=0) + QUOTE_TTL
        if pilot_approval:
            quote_expires_at = min(quote_expires_at, pilot_approval.expires_at.replace(microsecond=0))
        if not pilot_amount_conflict:
            quote_token = issue_delivery_quote(digest, settings.jwt_secret.get_secret_value(),
                                               quote_id=quote_id, expires_at=quote_expires_at)
        if not voucher and not loyalty_points:
            mixed_voucher_proof = _mixed_quote_proof(db, customer_id, mixed_shop_id, 'INTERNAL', delivery_date,
                ((item, line_amounts[item.id]) for item in cart_items), quote_expires_at,
                net_freight=total_fee, payment_method=payment_method)
        if saved_address is not None and payment_method in (None, 'COD', 'PAYOS'):
            shipping_voucher_proof = shipping_voucher_preview.quote_proof(db, customer_id, mixed_shop_id,
                'INTERNAL', saved_address.city, (item.id for item in cart_items), delivery_date, subtotal, original_fee, quote_expires_at,
                payment_method=payment_method)
    return {"delivery_type": requested_type,
            "tariff_type": tariff_type,
            "delivery_date": delivery_date,
            "time_slot": time_slot,
            "tariff_status": "CONFIGURED",
            "tariff_version": tariff_version,
            "eligible": eligible,
            "availability": all(row["availability"] for row in details),
            "tariff_configured": tariff_configured,
            "road_distance_status": _distance_source() if len(known_distances) == len(details) else next(
                (row["road_distance_status"] for row in details if row["road_distance_status"] not in {"AVAILABLE", "SIMULATED"}), "AVAILABLE"
            ),
            "distance_source": _distance_source() if len(known_distances) == len(details) else None,
            "reason": next((row["reason"] for row in details if row["reason"]), None),
            "distance_km": max(known_distances) if eligible else None,
            "rounded_distance_km": details[0]["rounded_distance_km"] if len(details) == 1 else None,
            "estimated_minutes": max(known_etas) if known_etas else None,
            "fee": total_fee,
            "total_fee": total_fee,
            "subtotal": subtotal,
            "discount_amount": discount + redemption.discount if discount is not None else None,
            "voucher_discount_vnd": discount,
            **({"pilot_amount_required_vnd": pilot_amount} if pilot_amount_conflict else {}),
            **minimum_order_payable.quote_fields(payment_method, adjusted=voucher_adjusted),
            "loyalty_discount_vnd": redemption.discount,
            "loyalty_limit_points": redemption.limit,
            "loyalty_rate_vnd": redemption.rate,
            "total_amount": total,
            "voucher_code": voucher.code if voucher else None,
            "delivery_quote_token": quote_token,
            "quote_id": quote_id,
            "quote_expires_at": quote_expires_at,
            **({'mixed_voucher_proof': mixed_voucher_proof} if mixed_voucher_proof else {}),
            **({'shipping_voucher_proof': shipping_voucher_proof} if shipping_voucher_proof else {}),
            **({'shipping_voucher': local_freight} if local_freight else {}),
            **({'goods_vouchers': stack.quote_vouchers()} if stack else {}),
            "eta_min": min(known_etas) if known_etas and eligible else None,
            "eta_max": max(known_etas) if known_etas and eligible else None,
            "shops": details}

@router.get("/products/{product_id}/availability")
def product_availability(product_id:int,delivery_date:date,db:Session=Depends(get_db)):
    product=db.scalar(select(Product).join(Shop).options(selectinload(Product.variants)).where(
        Product.id == product_id, Product.status == "ACTIVE", Shop.status == "ACTIVE"))
    if not product: raise HTTPException(404,"Product not found")
    result=[]
    for v in product.variants:
        ok,earliest,remaining,reason=availability_for_variant(v,delivery_date,db)
        result.append({"variant_id":v.id,"variant_name":v.name,"availability_type":v.availability_type,"earliest_available_date":earliest,"remaining_capacity":remaining,"available":ok,"reason":reason})
    return {"product_id":product_id,"delivery_date":delivery_date,"variants":result}

def _checkout_replay(db, user, key, request_hash, response):
    if key is None:
        return None
    prior = db.scalar(select(CheckoutRequest).where(
        CheckoutRequest.customer_id == user.id, CheckoutRequest.idempotency_key == key
    ))
    if prior is None:
        return None
    if prior.request_hash != request_hash:
        raise HTTPException(409, "Idempotency-Key was already used for a different checkout request")
    from app.services import payos_orders
    if not payos_orders.guarded_pilot_order_id_allowed(db, prior.order_id):
        commercial_cod.require_order(db, prior.order_id)
    response.status_code = 200
    return get_order(prior.order_id, user, db)


@router.get("/orders/checkout/recovery")
def checkout_recovery(
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)],
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_customer_role(user)
    response.headers["Cache-Control"] = "no-store"
    row = db.execute(select(Order.id, Payment.method).join(
        CheckoutRequest, CheckoutRequest.order_id == Order.id
    ).outerjoin(Payment, Payment.order_id == Order.id).where(
        CheckoutRequest.customer_id == user.id,
        CheckoutRequest.idempotency_key == idempotency_key,
        Order.customer_id == user.id,
    )).first()
    # Absence is only a snapshot. A request whose response was lost can still be running.
    return {"order_id": row[0], "payment_method": row[1]} if row else {"order_id": None}


@router.post("/orders/checkout",response_model=OrderOut,status_code=201)
def checkout(payload:CheckoutIn,response:Response,user:User=Depends(current_user),db:Session=Depends(get_db),idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    from app.services import external_fulfillment as external, payos_orders
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể đặt hàng")
    is_external=getattr(payload,'delivery_type',None)=='EXTERNAL'
    if is_external:
        external.require_test()
        if payload.payment_method!='PAYOS':raise HTTPException(403,'Kiện ngoài chưa hỗ trợ COD hoặc ví; cần thanh toán trước đã xác minh.')
    guarded = commercial_cod.guarded()
    isolated_pilot = (guarded and payos_orders.isolated_pilot_enabled()
                      and payos_orders.isolated_pilot_checkout_allowed(db, user.id, payload.payment_method))
    live_payos_pilot = (guarded and payload.payment_method == "PAYOS"
                        and limited_payos.configured() and limited_payos.checkout_customer(db, user.id))
    guarded_pilot = isolated_pilot or live_payos_pilot
    guarded_cod = guarded and not guarded_pilot
    if live_payos_pilot:
        limited_payos.require_unsubsidized(payload.voucher_code, payload.platform_voucher_code,
            payload.shipping_voucher_hold_id, payload.mixed_shop_id, payload.mixed_voucher_plan_id, payload.loyalty_points)
    if guarded_cod:
        if not commercial_cod.enabled() or payload.payment_method != 'COD':
            raise HTTPException(403, 'Chỉ COD được mở; yêu cầu chưa tạo đơn hoặc giữ tồn kho.')
        commercial_cod.require_activation(db)
    if guarded and payload.loyalty_points:
        raise HTTPException(403, 'Điểm thưởng chưa được mở sử dụng trong đợt này.')
    if settings.commercial_live and not settings.commercial_checkout_available_for(user.id):
        raise HTTPException(503, "COMMERCIAL_CHECKOUT_UNAVAILABLE")
    if settings.payment_policy_test_enabled:
        from app.services import payment_policy

        if not settings.policy_public_checkout_enabled or not payment_policy.test_database(db):
            raise HTTPException(503, "COMMERCIAL_CHECKOUT_UNAVAILABLE")
    if idempotency_key is not None and isinstance(idempotency_key, str):
        idempotency_key = idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 200:
            raise HTTPException(400, "Idempotency-Key must contain between 1 and 200 characters")
    else:
        idempotency_key = None
    if settings.commercial_live and idempotency_key is None:
        raise HTTPException(400, "COMMERCIAL_IDEMPOTENCY_KEY_REQUIRED")
    _require_mixed_checkout(payload.mixed_shop_id, user.id, payload.cart_item_ids)
    local_freight_requested = payload.shipping_voucher_hold_id is not None and not is_external
    if local_freight_requested and (payload.payment_method not in {"COD", "PAYOS"} or not payload.address_id or payload.loyalty_points):
        raise HTTPException(422, 'Chọn nhóm nội thành và địa chỉ đã lưu. Tổ hợp này chưa hỗ trợ điểm thưởng.')
    hash_exclusions = {"delivery_quote_token", "expected_total"}
    if payload.mixed_shop_id is None:
        hash_exclusions.add("mixed_shop_id")
    if payload.mixed_voucher_plan_id is None:
        hash_exclusions.add("mixed_voucher_plan_id")
    if payload.shipping_voucher_hold_id is None:
        hash_exclusions.add('shipping_voucher_hold_id')
    if payload.platform_voucher_code is None:
        hash_exclusions.add('platform_voucher_code')
    if not payload.external_tariffs:hash_exclusions.add("external_tariffs")
    if payload.external_dispatch_date is None:hash_exclusions.add("external_dispatch_date")
    if not payload.loyalty_points:
        hash_exclusions.add("loyalty_points")  # Keep pre-redemption idempotency keys replayable.
    request_hash = hashlib.sha256(json.dumps(
        payload.model_dump(mode="json", exclude=hash_exclusions), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()

    customer_id = user.id
    live_routing = not is_external and settings.road_distance_provider.strip().casefold() == "vietmap"
    prior = _checkout_replay(db, user, idempotency_key, request_hash, response)
    if prior is not None:
        return prior
    if local_freight_requested and not local_goods_vouchers.available(db):
        raise HTTPException(409, 'Chưa mở voucher cước COD nội thành trên TEST.')
    is_payos = payload.payment_method == "PAYOS"
    is_demo = payload.payment_method == "DEMO"
    is_cod = payload.payment_method == "COD"
    is_wallet = payload.payment_method == "WALLET"
    if settings.academic_demo:
        if not (is_demo or is_cod or is_wallet):
            raise HTTPException(400, "ACADEMIC_DEMO_PAYMENT_OR_COD_OR_WALLET_ONLY")
    elif is_demo:
        raise HTTPException(400, "DEMO_PAYMENT_UNAVAILABLE")
    if is_demo and idempotency_key is None:
        raise HTTPException(400, "DEMO_IDEMPOTENCY_KEY_REQUIRED")
    if payload.payment_method == "QR_BANKING" or (
        is_payos and not live_payos_pilot and not payos_checkout_available(db, customer_id)
    ):
        raise HTTPException(503, "PAYMENT_PROVIDER_UNAVAILABLE")
    if payload.payment_method not in {"WALLET", "COD", "PAYOS", "DEMO"}:
        raise HTTPException(400, "UNSUPPORTED_PAYMENT_METHOD")
    if is_payos and idempotency_key is None:
        raise HTTPException(400, "PAYOS_IDEMPOTENCY_KEY_REQUIRED")
    identity = (user.role, user.status, user.session_version)
    if live_payos_pilot and not live_routing:
        raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
    if live_routing:
        address = _quote_address(db, customer_id, payload.address_id)
        _, shops = _quote_cart(db, customer_id, payload.cart_item_ids, strict_selection=False)
        snapshot = _routing_points(db, address, shops)
        estimates, route_failures = _fetch_road_estimates(
            db, snapshot[2], payload.requested_delivery_date, payload.requested_time_slot
        )

    # Serialize checkout attempts for one customer. This also protects legacy
    # clients that do not send an idempotency key from consuming the same cart
    # twice concurrently. A keyed replay returns the original committed order.
    _acquire_sqlite_write_lock(db, "Another checkout is in progress")
    locked_identity = db.execute(
        select(User.role, User.status, User.session_version).where(User.id == customer_id).with_for_update()
    ).one_or_none()
    if locked_identity is None or tuple(locked_identity) != identity:
        raise HTTPException(401, "Checkout session changed. Sign in again.")
    prior = _checkout_replay(db, user, idempotency_key, request_hash, response)
    if prior is not None:
        return prior
    saved_address = None
    if is_external:external.destination(db,payload,user.id)
    if guarded_pilot:
        payos_orders.lock_pilot_slot(db)
        slot_used = limited_payos.slot_used(db) if live_payos_pilot else payos_orders.pilot_slot_used(db)
        if slot_used:
            raise HTTPException(409, "PAYOS_PILOT_SLOT_USED")
        if live_payos_pilot and not payos_checkout_available(db, customer_id):
            raise HTTPException(403, "PAYOS_PILOT_CHECKOUT_CLOSED")
    if is_demo and db.scalar(select(Order.id).join(Payment).where(
            Order.customer_id == customer_id, Order.status == "PENDING_PAYMENT", Payment.method == "DEMO"
    ).limit(1)) is not None:
        raise HTTPException(409, "Hãy hoàn tất hoặc hủy thanh toán mô phỏng đang chờ trong Đơn hàng của tôi.")
    if payload.address_id is not None:
        saved_address_query = select(CustomerAddress).where(
            CustomerAddress.id == payload.address_id,
            CustomerAddress.customer_id == user.id,
        )
        if live_routing or is_external:
            saved_address_query = saved_address_query.with_for_update(read=True)
        saved_address = db.scalar(saved_address_query)
        if not saved_address:
            raise HTTPException(404, "Không tìm thấy địa chỉ nhận hàng")
        # A saved address is only a convenience for filling checkout; retain the
        # existing checkout fields for backwards compatibility with API clients.
        payload.recipient_name = saved_address.recipient_name
        payload.recipient_phone = saved_address.recipient_phone
        payload.shipping_address = saved_address.address
        payload.shipping_city = saved_address.city
        payload.shipping_district = saved_address.district
        payload.latitude = saved_address.latitude
        payload.longitude = saved_address.longitude
        if payload.delivery_note is None:
            payload.delivery_note = saved_address.note
    if payload.delivery_note is not None and (len(payload.delivery_note) > 2000 or "\x00" in payload.delivery_note):
        raise HTTPException(422, "Ghi chú giao hàng tối đa 2.000 ký tự và không chứa ký tự NUL.")
    # Validate after resolving saved data and after replay checks. Never edit history.
    try:
        address_text(payload.shipping_address, required=True)
        address_text(payload.shipping_city)
        address_text(payload.shipping_district)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    try:
        payload.recipient_name = person_name(payload.recipient_name)
    except ValueError as error:
        message = "Hãy sửa tên người nhận trong sổ địa chỉ." if saved_address else str(error)
        raise HTTPException(422, message) from None
    try:
        payload.recipient_phone = contact_phone(payload.recipient_phone)
    except ValueError as error:
        message = "Hãy sửa số điện thoại người nhận trong sổ địa chỉ." if saved_address else str(error)
        raise HTTPException(422, message) from None
    cart=db.scalar(select(Cart).options(selectinload(Cart.items).selectinload(CartItem.product).selectinload(Product.shop),selectinload(Cart.items).selectinload(CartItem.variant)).where(Cart.user_id==user.id))
    if not cart or not cart.items: raise HTTPException(400,"Cart is empty")
    # Resolve the purchased subset. Unselected cart lines are intentionally
    # left untouched so the customer can keep them for a later order.
    checkout_items=list(cart.items)
    if payload.cart_item_ids is not None:
        wanted={int(x) for x in payload.cart_item_ids}
        known={ci.id for ci in checkout_items}
        if not wanted or wanted - known:
            raise HTTPException(400,"Có sản phẩm đã chọn không còn trong giỏ hàng")
        checkout_items=[ci for ci in checkout_items if ci.id in wanted]
    if payload.requested_delivery_date < _business_today():
        raise HTTPException(400, "Delivery date cannot be in the past")
    normalized_type = payload.delivery_type.upper()
    if normalized_type not in {"STANDARD", "SCHEDULED", "EXPRESS", "FAST"} and not is_external:
        raise HTTPException(400, "Unsupported delivery_type")
    tariff_type = "STANDARD" if normalized_type in {"STANDARD", "SCHEDULED"} else "EXPRESS"
    shop_groups = defaultdict(list)
    shop_subtotals = defaultdict(Decimal)
    shop_ids = sorted({ci.product.shop_id for ci in checkout_items if ci.product and ci.product.shop_id is not None})
    # Capacity reservation locks shops in this order too. Acquire an exclusive
    # lock up front to serialize default-slot creation and avoid lock upgrades.
    checkout_shops = {shop.id: shop for shop in db.scalars(
        select(Shop).where(Shop.id.in_(shop_ids)).order_by(Shop.id)
        .with_for_update().execution_options(populate_existing=True)
    )}
    db.scalars(select(Product).where(Product.id.in_(sorted({ci.product_id for ci in checkout_items}))).order_by(Product.id)
        .with_for_update(key_share=True).execution_options(populate_existing=True)).all()
    _require_mixed_shop(payload.mixed_shop_id, (ci.product.shop_id for ci in checkout_items if ci.product))
    db.scalars(select(ProductVariant).where(ProductVariant.id.in_(sorted({ci.variant_id for ci in checkout_items}))).order_by(ProductVariant.id)
        .with_for_update().execution_options(populate_existing=True)).all()
    for ci in checkout_items:
        if not ci.product or not ci.variant or not ci.product.shop: raise HTTPException(400,f"Product {ci.product_id} is unavailable")
        try:
            validate_commerce_status(ci.product.shop, ci.product, ci.variant)
        except DeliveryValidationError as exc:
            raise HTTPException(409, exc.message)
        if not is_external and ci.variant.shipping_method=='EXTERNAL':raise HTTPException(409,'SKU này chỉ giao qua hãng. Hãy checkout riêng các kiện ngoài.')
        ok,earliest,remaining,reason=availability_for_variant(ci.variant,payload.external_dispatch_date if is_external else payload.requested_delivery_date,db,ci.quantity)
        if not ok:
            if live_payos_pilot:
                raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
            if is_external:raise HTTPException(409,'SKU không đủ tồn kho, công suất hoặc thời gian chuẩn bị cho ngày bàn giao; hãy lấy lại báo giá.')
            if reason=="preorder_window":
                raise HTTPException(400,f"{ci.product.name} - {ci.variant.name} requires ordering by {earliest}")
            if reason=="calendar_missing":
                raise HTTPException(400,f"{ci.product.name} - {ci.variant.name} has no capacity configured for {payload.requested_delivery_date}")
            if reason=="stock":
                raise HTTPException(400,f"{ci.product.name} - {ci.variant.name} only has {remaining} item(s) left")
            raise HTTPException(400,f"{ci.product.name} - {ci.variant.name} is not available for {payload.requested_delivery_date}")
        shop_id = ci.product.shop_id
        row = _checkout_line(db, ci)
        shop_groups[shop_id].append(row)
        shop_subtotals[shop_id] += row[2]
    subtotal = sum(shop_subtotals.values(), Decimal("0"))
    if is_external:
        packing_by_shop=external.parcels(db,payload,checkout_shops,shop_groups,user.id)
        shop_delivery_fees={shop_id:Decimal(value['fee_vnd']) for shop_id,value in packing_by_shop.items()}
        total_delivery_fee=sum(shop_delivery_fees.values(),Decimal(0))
        shop_distances={};shop_etas={};pickup_revisions={};destination_revision=None
    else:
        for shop in checkout_shops.values():
            _ensure_shop_delivery_slots(db, shop)
        # Every shop is its own fulfilment unit, even when two shops share a seller.
        # Never trust the legacy client distance; the configured road adapter must
        # return route kilometres. There is deliberately no Haversine fallback.
        shop_distances = {}
        shop_etas = {}
        pickup_revisions = {}
        destination_revision = None
        if live_routing:
            destination_revision = approval_revision(db, "customer-address", saved_address, lock=True)
            if not destination_revision:
                raise HTTPException(409, "DESTINATION_UNVERIFIED")
            for shop_id, shop in checkout_shops.items():
                revision = approval_revision(db, "shop", shop, lock=True)
                if not revision:
                    raise HTTPException(409, "PICKUP_UNVERIFIED")
                pickup_revisions[shop_id] = revision
            if (destination_revision, pickup_revisions) != snapshot[:2]:
                raise HTTPException(409, "DELIVERY_QUOTE_CHANGED")
        for shop in checkout_shops.values():
            actual_distance = None
            if live_routing:
                if shop.id in route_failures:
                    raise HTTPException(503, route_failures[shop.id])
                actual_distance, shop_etas[shop.id] = estimates[shop.id]
                reason = _route_window_reason(normalized_type, shop_etas[shop.id], payload.requested_delivery_date,
                                              payload.requested_time_slot)
                if reason:
                    raise HTTPException(409, reason)
            elif (payload.latitude is not None and payload.longitude is not None
                    and shop.latitude is not None and shop.longitude is not None):
                try:
                    actual_distance, shop_etas[shop.id] = _shop_road_estimate(
                        shop, payload.latitude, payload.longitude,
                    )
                except RoadDistanceError as exc:
                    raise HTTPException(503, exc.code)
            shop_distances[shop.id] = actual_distance
            if payload.shipping_city and shop.city and _norm_text(payload.shipping_city) != _norm_text(shop.city):
                raise HTTPException(400,f"Shop {shop.name} hiện chưa hỗ trợ giao tới thành phố {payload.shipping_city}")
            zone_eligible, matched_zone, zone_reason = check_zone_eligibility(shop.id, actual_distance, db)
            if actual_distance is None:
                raise HTTPException(409, "LOCATION_UNAVAILABLE: cần tọa độ Shop và địa chỉ giao để xác minh giao hàng")
            if not zone_eligible:
                if zone_reason == "zone_not_configured":
                    raise HTTPException(409, f"Khu vực giao hàng chưa được cấu hình cho shop {shop.name} (zone_not_configured)")
                raise HTTPException(409, f"Địa chỉ vượt bán kính khu vực giao hàng của shop {shop.name}")
            if live_routing and (reason := _route_mode_reason(shop, normalized_type, actual_distance)):
                raise HTTPException(409, reason)
            if payload.delivery_type == "EXPRESS" and not shop.express_enabled:
                raise HTTPException(409, f"Express không khả dụng tại shop {shop.name}")
            if shop.service_area and payload.shipping_district:
                area=_norm_text(shop.service_area)
                if _norm_text(payload.shipping_district) not in area and _norm_text(shop.district or "") != _norm_text(payload.shipping_district):
                    # Service area is advisory; only reject when a city is explicitly different. District can be outside the typed list and still be handled manually.
                    pass
            try:
                validate_shop_delivery_hours(shop.opening_time, shop.closing_time, payload.requested_time_slot)
            except DeliveryValidationError as exc:
                raise HTTPException(400, f"{exc.message}: {shop.name}")
        # Each shop has an hourly delivery capacity. A slot is usable only when every shop in the cart has capacity.
        unavailable=[]
        for shop in checkout_shops.values():
            ok_slot,reserved,cap,reason=_shop_slot_state(shop,payload.requested_delivery_date,payload.requested_time_slot,db,payload.delivery_type)
            if not ok_slot:
                unavailable.append((shop,reserved,cap,reason))
        if unavailable:
            available_slots = sorted({row.time_slot for shop in checkout_shops.values() for row in db.scalars(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id, DeliverySlot.is_active.is_(True))).all()}, key=lambda value: _slot_minutes(value)[0])
            requested_start = _slot_minutes(payload.requested_time_slot)[0]
            candidates=[candidate for candidate in available_slots if candidate != payload.requested_time_slot and all(_shop_slot_state(shop,payload.requested_delivery_date,candidate,db,payload.delivery_type)[0] for shop in checkout_shops.values())]
            candidates.sort(key=lambda candidate: (abs(_slot_minutes(candidate)[0] - requested_start), _slot_minutes(candidate)[0]))
            suggestion=candidates[0] if candidates else None
            if suggestion:
                raise HTTPException(409,f"Khung {payload.requested_time_slot} đã đầy công suất. Khung gần nhất còn chỗ: {suggestion}")
            raise HTTPException(409,f"Khung {payload.requested_time_slot} đã đầy công suất và hôm đó không còn khung phù hợp cho toàn bộ shop trong giỏ hàng.")

        shop_delivery_fees = {}
        packing_by_shop = {}
        pricing = settings.parcel_pricing
        try:
            for shop_id, distance in shop_distances.items():
                if distance is None:
                    raise DeliveryTariffError("DISTANCE_UNAVAILABLE", "Road distance is unavailable")
            shop_delivery_fees = {shop_id: Decimal(fee)
                                  for shop_id, fee in quote_parcel_fees(tariff_type, shop_distances).items()}
            if pricing:
                profiles = shipping_profiles(db, checkout_items)
                for shop_id, rows in shop_groups.items():
                    _, packing, fee = _parcel_fee(tariff_type, shop_distances[shop_id], pricing,
                                                 [row[0] for row in rows], profiles)
                    packing_by_shop[shop_id] = packing
                    shop_delivery_fees[shop_id] = Decimal(fee)
            total_delivery_fee = sum(shop_delivery_fees.values(), Decimal("0"))
        except DeliveryTariffError as exc:
            raise HTTPException(409 if exc.code in {"PACKING_PROFILE_REQUIRED", "PARCEL_OUTSIDE_LIMITS"} else 503, exc.code)

    shipping_voucher = None
    if payload.shipping_voucher_hold_id:
        active_shop = payload.mixed_shop_id
        gross_shipping_fee = shop_delivery_fees[active_shop]
        if is_external:
            shipping_voucher = shipping_voucher_orders.allocation(
                db, payload, customer_id, checkout_items, subtotal, gross_shipping_fee)
        else:
            shipping_voucher = local_shipping_vouchers.allocation(
                db, hold_id=payload.shipping_voucher_hold_id, customer_id=customer_id, shop_id=active_shop,
                lines=checkout_items, gross_goods=subtotal, gross_fee=gross_shipping_fee, city=payload.shipping_city,
                service_date=payload.requested_delivery_date, payment_method=payload.payment_method)
        total_delivery_fee = Decimal(shipping_voucher['customer_shipping_vnd'])
    lines = [(item, gross) for rows in shop_groups.values() for item, _, gross, _ in rows]
    stack = None
    if payload.platform_voucher_code:
        if is_external:
            stack = carrier_voucher_stack.price(
                db, payload, customer_id, shop_subtotals, lines, total_delivery_fee, _price_checkout_voucher, lock=True)
        else:
            stack = local_goods_vouchers.price(
                db, customer_id, payload.mixed_shop_id, payload.voucher_code, payload.platform_voucher_code,
                shop_subtotals, lines, total_delivery_fee, _price_checkout_voucher, payment_method=payload.payment_method, lock=True)
        voucher, primary_discount, _, voucher_line_ids, _ = stack.primary
        mixed_voucher, voucher_adjusted = None, stack.adjusted
    else:
        voucher, primary_discount, voucher_line_ids, mixed_voucher, voucher_adjusted = _checkout_group_voucher(
            db, customer_id, payload.voucher_code, shop_subtotals, lines=lines, lock=True,
            mixed_shop_id=payload.mixed_shop_id, mixed_voucher_plan_id=payload.mixed_voucher_plan_id,
            fulfillment='EXTERNAL' if is_external else 'INTERNAL',
            net_freight=total_delivery_fee, payment_method=payload.payment_method,
        )
    shop_lines = stack.shop_lines if stack else {}
    discount = primary_discount + (stack.shop_discount if stack else 0)
    if shipping_voucher:
        # Cancellation takes the goods-voucher lock before the shipping-voucher lock.
        if is_external:
            locked_shipping_voucher = shipping_voucher_orders.allocation(
                db, payload, customer_id, checkout_items, subtotal, gross_shipping_fee, lock=True)
        else:
            locked_shipping_voucher = local_shipping_vouchers.allocation(
                db, hold_id=payload.shipping_voucher_hold_id, customer_id=customer_id, shop_id=active_shop,
                lines=checkout_items, gross_goods=subtotal, gross_fee=gross_shipping_fee, city=payload.shipping_city,
                service_date=payload.requested_delivery_date, payment_method=payload.payment_method, lock=True)
            if subtotal - discount <= 0:
                method = 'COD' if payload.payment_method == 'COD' else 'payOS'
                raise HTTPException(409, f'{method} nội thành cần số tiền hàng thực thu dương cho mỗi kiện.')
        if locked_shipping_voucher != shipping_voucher:
            raise HTTPException(409, 'DELIVERY_QUOTE_CHANGED')
        shop_delivery_fees[active_shop] = total_delivery_fee
        if is_external:
            packing_by_shop[active_shop] = packing_by_shop[active_shop] | {
                'fee_vnd': shipping_voucher['customer_shipping_vnd'], 'shipping_voucher': shipping_voucher}
    if stack and is_external:
        packing_by_shop[payload.mixed_shop_id] = packing_by_shop[payload.mixed_shop_id] | {
            'stacked_shop_voucher': stack.quote_binding()}
    priced_amounts = {item.id: gross - shop_lines.get(item.id, 0) for item, gross in lines}
    line_discounts, redemption = _checkout_discounts(
        db, customer_id, payload.loyalty_points, checkout_items, priced_amounts,
        voucher_line_ids, primary_discount, lock=True, mixed_voucher=mixed_voucher)
    loyalty_discount = redemption.discount
    total = _checkout_total(subtotal, total_delivery_fee, discount + loyalty_discount,
                            payment_method=payload.payment_method)
    loyalty_policy = redemption.policy
    voucher_policy = commercial_vouchers.funding_policy(db, voucher)
    if guarded_cod and voucher_policy and voucher_policy['platform_bps'] > 0:
        raise HTTPException(403, 'COD đợt mở này chỉ sử dụng voucher do Seller tài trợ.')
    quote_id = None
    accepted_quote = None
    if is_external:
        digest=external.digest(payload,user.id,checkout_items,shop_delivery_fees,packing_by_shop,subtotal,voucher,discount,
            {item.id:gross for rows in shop_groups.values() for item,_,gross,_ in rows},voucher_line_ids,voucher_policy,redemption)
        quote_id=verified_delivery_quote_id(payload.delivery_quote_token,digest,settings.jwt_secret.get_secret_value())
        if not quote_id or db.get(DeliveryQuoteRedemption,quote_id) is not None:raise HTTPException(409,'DELIVERY_QUOTE_CHANGED')
    elif live_routing or settings.delivery_calendar_enabled or pricing or payload.mixed_shop_id is not None:
        digest = delivery_quote_digest(
            user.id, payload.address_id, (payload.latitude, payload.longitude), normalized_type,
            payload.requested_delivery_date, payload.requested_time_slot, checkout_items, shop_delivery_fees,
            location_revisions=(destination_revision, *(pickup_revisions[key] for key in sorted(pickup_revisions))) if live_routing else (),
            parcel_distances=shop_distances, subtotal=subtotal,
            voucher_code=voucher.code if voucher else None, discount=discount,
            packing=packing_by_shop,
            line_amounts={item.id: amount for rows in shop_groups.values() for item, _, amount, _ in rows},
            voucher_line_ids=voucher_line_ids,
            voucher_funding_id=voucher_policy["id"] if voucher_policy else None,
            loyalty_policy_id=loyalty_policy.id if loyalty_policy else None,
            loyalty_points=redemption.points, loyalty_rate=redemption.rate,
            mixed_shop_id=payload.mixed_shop_id,
            mixed_voucher_plan_id=payload.mixed_voucher_plan_id,
            local_voucher_terms=_local_quote_voucher_terms(shipping_voucher, stack),
        )
        accepted_quote = verified_delivery_quote(payload.delivery_quote_token, digest, settings.jwt_secret.get_secret_value())
        quote_id = accepted_quote[0] if accepted_quote else None
        if not quote_id or db.get(DeliveryQuoteRedemption, quote_id) is not None:
            raise HTTPException(409, "DELIVERY_QUOTE_CHANGED")

    if is_payos:
        if live_payos_pilot:
            pilot_approval = limited_payos.require_terms(
                checkout_items, address_id=payload.address_id, delivery_type=payload.delivery_type,
                delivery_date=payload.requested_delivery_date, time_slot=payload.requested_time_slot,
            )
            limited_payos.require_route_revisions(pilot_approval, destination_revision, pickup_revisions)
            limited_payos.require_totals(pilot_approval, subtotal, total_delivery_fee, total)
            if not accepted_quote:
                raise HTTPException(409, "DELIVERY_QUOTE_CHANGED")
        if guarded_pilot:
            payos_orders.require_pilot_skus(item.variant_id for item in checkout_items)
            if len(shop_groups) != 1:
                raise HTTPException(409, "PAYOS_SINGLE_SHOP_PILOT")
        if not live_payos_pilot and not checkout_amount_allowed(total):
            raise HTTPException(409, "PAYOS_PILOT_AMOUNT_LIMIT")
        if not is_external and len(shop_groups) != 1:
            raise HTTPException(409, "PAYOS_SINGLE_SHOP_PILOT")
        try:
            whole_vnd(total)
        except PaymentProtocolError:
            raise HTTPException(409, "PAYOS_WHOLE_VND_REQUIRED") from None
        try:
            deadline=external.dispatch_deadline(payload.external_dispatch_date) if is_external else slot_start(payload.requested_delivery_date,payload.requested_time_slot)
            if datetime.now(timezone.utc) + LINK_LIFETIME >= deadline:
                raise PaymentProtocolError("Insufficient time for a payOS link")
        except PaymentProtocolError:
            raise HTTPException(409, "PAYOS_DELIVERY_WINDOW_TOO_SOON") from None
        if db.scalar(select(Order.id).join(Payment).where(
                Order.customer_id == customer_id, Order.status == "PENDING_PAYMENT",
                Payment.method == "PAYOS").limit(1)) is not None:
            raise HTTPException(409, "PAYOS_PENDING_ORDER_EXISTS")
    if guarded_cod and total > settings.commercial_cod_max_order_vnd:
        raise HTTPException(409, 'Tổng đơn COD vượt hạn mức đang áp dụng.')
    if ((is_external or live_routing or settings.delivery_calendar_enabled or pricing or payload.mixed_shop_id is not None) and payload.expected_total is None) or (
        payload.expected_total is not None and payload.expected_total != total
    ):
        raise HTTPException(409, "CHECKOUT_TOTAL_CHANGED")

    if settings.financial_ledger_w03_test_enabled:
        from app.services import financial_ledger_w03

        financial_ledger_w03.require_expansion(db)
    if settings.commercial_live and not guarded_pilot:
        from app.commercial_runtime import pilot_capacity_available

        if not pilot_capacity_available(db, total, customer_id, settings.commercial_pilot_total_vnd,
                                        settings.commercial_pilot_customer_daily_vnd, wallet_payment=is_wallet):
            raise HTTPException(409, "COMMERCIAL_PILOT_EXPOSURE_LIMIT")

    try:
        for shop in ([] if is_external else sorted(checkout_shops.values(), key=lambda item: item.id)):
            reserve_delivery_slot_capacity(
                db,
                shop.id,
                payload.requested_delivery_date,
                payload.requested_time_slot,
                quantity=1,
                delivery_type=payload.delivery_type,
            )
        reservations = {}
        for ci in sorted(checkout_items, key=lambda item: (item.variant_id, item.id)):
            allocation = {}
            reserve_variant_stock(db, ci.variant_id, ci.quantity, required_date=date.fromisoformat(packing_by_shop[ci.product.shop_id]["arrives_to"]) if is_external else payload.requested_delivery_date,
                                  allocation=allocation)
            if live_payos_pilot and settings.payos_limited_live_fulfillment_enabled and allocation.get('source') == 'BATCH':
                db.rollback()
                raise HTTPException(409, 'SKU pilot chưa được nghiệm thu xuất kho theo lô.')
            calendar = reserve_variant_capacity(
                db,
                ci.variant_id,
                payload.external_dispatch_date if is_external else payload.requested_delivery_date,
                ci.quantity,
            )
            allocation["calendar_id"] = calendar.id if calendar else None
            if is_external:allocation["calendar_date"]=payload.external_dispatch_date.isoformat()
            reservations[ci.id] = allocation
    except InventoryReservationError as exc:
        db.rollback()
        status_code = 409 if exc.code in {"SLOT_FULL", "CAPACITY_EXCEEDED", "OUT_OF_STOCK"} else 400
        raise HTTPException(status_code, exc.message)

    eta_min,eta_max=(None,None) if is_external else (min(shop_etas.values()),max(shop_etas.values()))
    distance_source = None if is_external else _distance_source()
    is_cod = payload.payment_method == "COD"
    is_wallet = payload.payment_method == "WALLET"
    # COD and WALLET enter fulfilment immediately. Online methods remain pending.
    shop_distances = {shop_id: snapshot_distance_km(distance) for shop_id, distance in shop_distances.items()}
    known_distances = list(shop_distances.values())
    initial_order_status = "CONFIRMED" if (is_cod or is_wallet) else "PENDING_PAYMENT"
    initial_payment_status = "PAID" if is_wallet else "UNPAID"
    order=Order(customer_id=user.id,total_amount=total,subtotal=subtotal,discount_amount=discount+loyalty_discount,voucher_code=voucher.code if voucher and discount else None,delivery_fee=total_delivery_fee,delivery_type=payload.delivery_type,delivery_distance_km=max(known_distances) if known_distances else None,delivery_distance_source=distance_source,delivery_eta_min=eta_min,delivery_eta_max=eta_max,shipping_address=payload.shipping_address,shipping_city=payload.shipping_city,shipping_district=payload.shipping_district,shipping_latitude=payload.latitude,shipping_longitude=payload.longitude,recipient_name=payload.recipient_name,recipient_phone=payload.recipient_phone,delivery_note=payload.delivery_note,requested_delivery_date=payload.requested_delivery_date,requested_time_slot=payload.requested_time_slot,status=initial_order_status,payment_status=initial_payment_status,confirmed_at=_legacy_utc_now() if initial_order_status == "CONFIRMED" else None)
    if commercial_cod.guarded():
        order.created_at = db.scalar(text("SELECT timezone('UTC', clock_timestamp())"))
        db.info['payos_pilot_pending_order' if guarded_pilot else 'cod_checkout_pending_order'] = order
    db.add(order); db.flush(); order.order_code = _new_order_code(order.id)
    if guarded_pilot:
        db.info.pop('payos_pilot_pending_order', None)
        if isolated_pilot and order.id <= settings.commercial_cod_after_order_id:
            raise HTTPException(409, "PAYOS_PILOT_WATERMARK")
        db.info['payos_pilot_creating_order_id'] = order.id
    elif guarded_cod:
        db.info.pop('cod_checkout_pending_order', None)
        db.info.setdefault('cod_creating_orders', set()).add(order.id)
    if settings.commercial_live:
        source = order_origin(settings.commercial_data_mode, customer_id, settings.commercial_owner_customer_ids)
        db.execute(text("INSERT INTO public.commercial_order_origin (order_id, data_mode, source, money_version) VALUES (:id, :mode, :source, 1)"),
                   {"id": order.id, "mode": settings.commercial_data_mode, "source": source})
    if loyalty_policy is not None:
        commercial_loyalty.snapshot_order(db, order, loyalty_policy)
    if mixed_voucher:
        mixed_voucher_reservations.attach_order(db, mixed_voucher, order.id)
    elif voucher and primary_discount:
        voucher.used_count += 1
        db.add(VoucherRedemption(voucher_id=voucher.id, customer_id=user.id, order_id=order.id,
                                 code=voucher.code, discount_amount=primary_discount))
    if stack:
        stack.shop.used_count += 1

    minimum_order_payable.snapshot(
        db, order, payload.payment_method, voucher_adjusted=voucher_adjusted,
        goods_discount=discount, loyalty_discount=loyalty_discount,
    )
    if is_wallet:
        pay_with_wallet(db, user_id=user.id, amount=total, order_id=order.id)
        payment_reference = f"WAL-{order.id}-{uuid4().hex[:8].upper()}"
        db.add(Payment(order_id=order.id, method="WALLET", amount=total, status="PAID", paid_at=_legacy_utc_now(), transaction_code=payment_reference))
    else:
        db.add(Payment(order_id=order.id, method=payload.payment_method, amount=total, status="PENDING"))

    sla_start, sla_deadline = delivery_sla_window(
        order.confirmed_at, payload.delivery_type, commercial_live=settings.commercial_live,
        delivery_date=payload.requested_delivery_date, time_slot=payload.requested_time_slot,
    )
    voucher_shares = commercial_vouchers.allocate_funding(line_discounts, voucher_policy["platform_bps"]) if voucher_policy else {}
    funded_items = []
    loyalty_parcels, loyalty_items = {}, {}
    for shop_id,rows in shop_groups.items():
        gross_sub=sum((r[2] for r in rows),Decimal("0"))
        goods_discount = sum((line_discounts.get(row[0].id, 0) + shop_lines.get(row[0].id, 0)
                              for row in rows), Decimal(0))
        shop=checkout_shops[shop_id]; seller_id=shop.seller_id
        loyalty_shop_discount = redemption.plan.parcel_points.get(shop_id, 0) * redemption.rate
        sub = gross_sub - goods_discount - loyalty_shop_discount
        seller = db.get(Seller, seller_id)
        rate = seller.commission_rate if seller else Decimal("5")
        if settings.commercial_live and (not rate.is_finite() or not 0 <= rate <= 100):
            raise HTTPException(409, "Tỷ lệ hoa hồng của cửa hàng cần được kiểm tra")
        voucher_credit = sum((voucher_shares.get(row[0].id, (0, 0))[1] for row in rows), Decimal(0))
        seller_goods = sub + loyalty_shop_discount + voucher_credit
        commission_basis = commercial_money.commission_base(sub, voucher_credit,
            {row[0].id: redemption.plan.item_vnd.get(row[0].id, 0) for row in rows}, voucher_line_ids, voucher_policy)
        commission = commercial_money.round_amount(commission_basis * rate / Decimal("100"), commercial_money.quantum())
        so=SellerOrder(order_id=order.id,seller_id=seller_id,shop_id=shop.id,subtotal=sub,commission_amount=commission,seller_payout=seller_goods-commission,status="CONFIRMED" if (is_cod or is_wallet) else "PENDING")
        so.fulfillment_method="EXTERNAL" if is_external else "INTERNAL"
        if settings.commercial_live:
            from app.services import merchant_sla
            merchant_sla.enroll(so)
        db.add(so); db.flush()
        if commission_basis > sub:
            commercial_subsidies.snapshot_commission(db, so.id, rate, voucher_credit, commission_basis - sub - voucher_credit)
        loyalty_parcels[shop_id] = so
        if not is_external:
            distance = shop_distances.get(shop.id)
            delivery_eta_min = delivery_eta_max = shop_etas[shop.id]
            delivery = Delivery(seller_order_id=so.id,shop_id=shop.id,recipient_name=payload.recipient_name,recipient_phone=payload.recipient_phone,address=payload.shipping_address,shipping_city=payload.shipping_city,shipping_district=payload.shipping_district,recipient_latitude=payload.latitude,recipient_longitude=payload.longitude,delivery_date=payload.requested_delivery_date,time_slot=payload.requested_time_slot,delivery_fee=shop_delivery_fees[shop.id],delivery_type=payload.delivery_type,distance_km=distance,distance_source=distance_source,eta_min=delivery_eta_min,eta_max=delivery_eta_max,sla_started_at=sla_start,sla_deadline_at=sla_deadline,status="WAITING_FOR_DRIVER" if payload.delivery_type in {"EXPRESS", "FAST"} else "SCHEDULED",tracking_code=f"FA-{order.id}-{so.id:04d}",note=payload.delivery_note)
            if (is_payos and delivery.delivery_type in dispatch_cutoff.STANDARD
                    and dispatch_cutoff.enrolled(order) and not delivery.sla_deadline_at):
                starts, ends = delivery_window(delivery.delivery_date, delivery.time_slot)
                delivery.sla_started_at, delivery.sla_deadline_at = starts.replace(tzinfo=None), ends.replace(tzinfo=None)
            if settings.commercial_live and (is_cod or is_wallet):
                merchant_sla.activate(so, delivery, order.confirmed_at)
            db.add(delivery)
            db.flush()
            seller_pickup.bind_delivery(db, delivery, shop, pickup_revisions.get(shop.id))
            if shop.id in packing_by_shop:
                db.add(DeliveryPackingSnapshot(delivery_id=delivery.id, details=packing_by_shop[shop.id]))
            if settings.delivery_calendar_enabled:
                starts_at, ends_at = delivery_window(delivery.delivery_date, delivery.time_slot)
                db.add(DeliveryAppointment(delivery_id=delivery.id, starts_at=starts_at, ends_at=ends_at))
            if not (is_payos or is_demo):
                ensure_delivery_job(db, delivery, user.id, pickup_revision=pickup_revisions.get(shop.id),
                                    destination_revision=destination_revision, enroll_cutoff=dispatch_cutoff.enrolled(order))
        refund_pricing=[]
        for ci,unit,line,opts in rows:
            line_discount = line_discounts.get(ci.id, Decimal("0"))
            post_shop_gross = priced_amounts[ci.id]
            net_line = post_shop_gross - line_discount - redemption.plan.item_vnd.get(ci.id, 0)
            order_item = OrderItem(order_id=order.id, seller_id=seller_id, shop_id=shop.id, product_id=ci.product_id,
                             variant_id=ci.variant_id, product_name=ci.product.name, variant_name=ci.variant.name,
                             option_summary=", ".join(o.name for o in opts) or None, quantity=ci.quantity,
                             unit_price=net_line/ci.quantity, line_total=net_line, inventory_reservation=reservations[ci.id])
            db.add(order_item)
            loyalty_items[ci.id] = order_item
            if is_external:
                refund_pricing.append(dict(item=order_item,cash_vnd=int(net_line),seller_discount_vnd=int(line_discount-voucher_shares.get(ci.id,(0,0))[1]),
                    platform_voucher_vnd=int(voucher_shares.get(ci.id,(0,0))[1]),loyalty_vnd=int(redemption.plan.item_vnd.get(ci.id,0)),
                    taxable_voucher_vnd=int(voucher_shares.get(ci.id,(0,0))[1]) if voucher_policy and voucher_policy['commission_basis']=='SELLER_GOODS_BEFORE_COMMISSION' else 0,
                    taxable_loyalty_vnd=int(redemption.plan.item_vnd.get(ci.id,0)) if voucher_policy and voucher_policy['commission_basis']=='SELLER_GOODS_BEFORE_COMMISSION' and ci.id in voucher_line_ids else 0,
                    refund_budget=voucher_policy['refund_budget'] if voucher_policy else 'RETAIN'))
            if line_discount:
                funded_items.append((order_item, post_shop_gross, line_discount, rate, voucher_shares.get(ci.id, (0, 0))[1]))
        if is_external:
            if stack:
                packing_by_shop[shop.id]['stacked_shop_voucher'] = carrier_voucher_stack.manifest_binding(
                    db, stack, loyalty_items)
                carrier_voucher_stack.snapshot(db, stack, order, so, loyalty_items)
            external.snapshot(db,order,so,quote_id,packing_by_shop[shop.id],refund_pricing=refund_pricing)
            if shipping_voucher:
                shipping_voucher_orders.attach(db, shipping_voucher, order, so)
        elif local_freight_requested:
            local_shipping_vouchers.attach(db, shipping_voucher, order, so)
            if stack:
                local_goods_vouchers.snapshot(db, stack, order, so, loyalty_items)
    if voucher and primary_discount:
        commercial_vouchers.snapshot_funding(db, voucher, funded_items, voucher_policy)
    loyalty_checkout.reserve(db, order, redemption, loyalty_parcels, loyalty_items, capture=is_wallet)
    # Only the purchased lines leave the cart; everything the customer did
    # not select is kept for a future order.
    for ci in list(checkout_items): db.delete(ci)
    if quote_id:
        db.add(DeliveryQuoteRedemption(quote_id=quote_id, order_id=order.id))
        if is_payos and not is_external:
            shop_id, = checkout_shops
            record_payos_routing_quote(db, order.id, quote_id, shop_id, payload.address_id,
                                       pickup_revisions[shop_id], destination_revision)
    if idempotency_key is not None:
        db.add(CheckoutRequest(
            customer_id=user.id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            order_id=order.id,
        ))
    if live_payos_pilot:
        limited_payos.register(db, order.id, user.id, pilot_approval, accepted_quote[1])
    db.commit()
    return get_order(order.id,user,db)

def get_order(order_id:int,user:User,db:Session):
    stmt=select(Order).options(selectinload(Order.items),selectinload(Order.payment),selectinload(Order.seller_orders).selectinload(SellerOrder.delivery)).where(Order.id==order_id,Order.customer_id==user.id)
    order=db.scalar(stmt)
    if not order: raise HTTPException(404,"Order not found")
    if settings.commercial_live and order.delivery_type == 'EXTERNAL':
        order.applied_vouchers = carrier_voucher_stack.order_vouchers(db, order)
    elif settings.commercial_live and settings.commercial_data_mode == 'TEST':
        order.applied_vouchers = local_goods_vouchers.order_vouchers(db, order)
    return order

@router.get("/orders",response_model=list[OrderOut])
def orders(user:User=Depends(current_user),db:Session=Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể xem đơn mua")
    return db.scalars(select(Order).options(selectinload(Order.items),selectinload(Order.payment),selectinload(Order.seller_orders).selectinload(SellerOrder.delivery)).where(Order.customer_id==user.id).order_by(Order.id.desc())).all()

@router.get("/orders/reviewable")
def reviewable_orders(order_id: int | None = None, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể đánh giá sản phẩm đã mua")
    query = (select(Order).options(selectinload(Order.items), selectinload(Order.seller_orders))
             .where(Order.customer_id == user.id).order_by(Order.id.desc()))
    if order_id is not None:
        query = query.where(Order.id == order_id)
    completed = db.scalars(query).all()
    if not completed:
        return []
    eligible = {order.id: receipt_service.verified_products(db, order) for order in completed}
    order_ids = [order.id for order in completed]
    product_ids = [item.product_id for order in completed for item in order.items]
    existing = {
        (review.order_id, review.product_id)
        for review in db.scalars(select(Review).where(Review.customer_id == user.id, Review.order_id.in_(order_ids), Review.product_id.in_(product_ids))).all()
    }
    return [
        {
            "order_id": order.id,
            "created_at": order.created_at,
            "items": [
                {
                    "product_id": item.product_id,
                    "product_name": item.product_name,
                    "variant_name": item.variant_name,
                    "quantity": item.quantity,
                    "reviewed": (order.id, item.product_id) in existing,
                }
                for item in order.items if item.product_id in eligible[order.id]
            ],
        }
        for order in completed if eligible[order.id]
    ]

@router.get("/orders/{order_id}",response_model=OrderOut)
def order_detail(order_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)): return get_order(order_id,user,db)

@router.post("/orders/{order_id}/pay",response_model=OrderOut)
def pay_order(order_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    order=get_order(order_id,user,db)
    if not order.payment: raise HTTPException(400,"Payment record missing")
    if order.payment.status=="PAID": return order
    if order.payment.method=="COD": raise HTTPException(400,"COD is paid on delivery")
    raise HTTPException(503, "Payment provider is not configured; payment remains pending")

@router.get("/wallet/me", response_model=WalletOut)
def get_my_wallet(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    if settings.commercial_live or settings.payment_policy_test_enabled:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == user.id))
        if wallet is None:
            return WalletOut(id=None, user_id=user.id, balance=Decimal("0"), is_active=False,
                             created_at=None, updated_at=None)
        return WalletOut.model_validate(wallet)
    _acquire_sqlite_write_lock(db, "Wallet is being updated")
    wallet = get_or_create_wallet(db, user.id, lock=True)
    db.commit()
    db.refresh(wallet)
    return WalletOut.model_validate(wallet).model_copy(update={"demo_topup_enabled": settings.demo_wallet_topup_enabled})


@router.post("/wallet/topup", response_model=WalletTransactionOut)
def topup_my_wallet(payload: WalletTopupIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    if not settings.demo_wallet_topup_enabled:
        raise HTTPException(503, "Nạp tiền mô phỏng chỉ khả dụng trong môi trường demo")
    _acquire_sqlite_write_lock(db, "Wallet is being updated")
    tx = topup_wallet(
        db,
        user_id=user.id,
        amount=payload.amount,
        description=payload.description or "Nạp tiền vào ví",
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(tx)
    return tx


@router.get("/wallet/transactions", response_model=list[WalletTransactionOut])
def get_wallet_transactions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer_role(user)
    stmt = (
        select(WalletTransaction).join(Wallet)
        .where(Wallet.user_id == user.id, WalletTransaction.tx_type.not_in(SELLER_MOVEMENTS))
        .order_by(WalletTransaction.created_at.desc())
    )
    return list(db.scalars(stmt).all())


@router.get("/admin/wallets", response_model=list[AdminWalletOut])
def admin_list_wallets(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    stmt = select(Wallet).options(selectinload(Wallet.user)).order_by(Wallet.created_at.desc())
    wallets = db.scalars(stmt).all()
    res = []
    for w in wallets:
        res.append(
            AdminWalletOut(
                id=w.id,
                user_id=w.user_id,
                user_name=w.user.full_name if w.user else f"User #{w.user_id}",
                user_email=w.user.email if w.user else "",
                user_role=w.user.role if w.user else "CUSTOMER",
                balance=w.balance,
                currency=w.currency,
                is_active=w.is_active,
                created_at=w.created_at,
                updated_at=w.updated_at,
            )
        )
    return res


@router.get("/admin/wallet-transactions", response_model=list[WalletTransactionOut])
def admin_list_wallet_transactions(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    stmt = (select(WalletTransaction).where(WalletTransaction.tx_type.not_in(SELLER_MOVEMENTS))
            .order_by(WalletTransaction.created_at.desc()).limit(200))
    return list(db.scalars(stmt).all())


def _cancellation_after_pickup(seller_order: SellerOrder) -> bool:
    if seller_order.status in {"DELIVERING", "DELIVERED", "FAILED"}:
        return True
    delivery = seller_order.delivery
    if not delivery:
        return False
    return delivery.status in {"PICKED_UP", "DELIVERING", "RETURN_PENDING", "DELIVERED", "FAILED"} or (
        delivery.job is not None and delivery.job.status in {
            "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "RETURN_PENDING", "DELIVERED", "FAILED",
        }
    )


def _release_cancelled_voucher(db: Session, order: Order) -> None:
    if order.voucher_code:
        mixed_voucher_reservations.release_cancelled_order(db, order.id)
        redemption = db.scalar(select(VoucherRedemption).where(
            VoucherRedemption.order_id == order.id, VoucherRedemption.customer_id == order.customer_id))
        stack_store = carrier_voucher_stack if order.delivery_type == 'EXTERNAL' else local_goods_vouchers
        shop_voucher_id = stack_store.active_shop(db, order.id)
        voucher_ids = {value for value in (redemption.voucher_id if redemption else None, shop_voucher_id) if value is not None}
        if voucher_ids:
            for voucher in db.scalars(select(Voucher).where(Voucher.id.in_(voucher_ids))
                                      .order_by(Voucher.id).with_for_update()):
                if voucher.id == shop_voucher_id:
                    stack_store.release_shop(db, order.id, voucher)
                elif voucher.used_count > 0:
                    voucher.used_count -= 1
            if redemption:
                db.delete(redemption)
    # Match checkout lock order: goods voucher before the shipping code.
    if order.delivery_type == 'EXTERNAL' and shipping_voucher_orders.installed(db):
        db.flush()
        shipping_voucher_orders.release_pre_handoff(db, order)
    elif order.delivery_type != 'EXTERNAL' and local_shipping_vouchers.order_snapshot(db, order.id):
        db.flush()
        local_shipping_vouchers.release_pre_handoff(db, order)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _acquire_sqlite_write_lock(db, "Another order update is in progress")
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.seller_orders).selectinload(SellerOrder.delivery).selectinload(Delivery.job).selectinload(DeliveryJob.driver),
            selectinload(Order.items),
            selectinload(Order.payment),
        )
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(404, "Đơn hàng không tồn tại")
    if user.role != "ADMIN" and order.customer_id != user.id:
        raise HTTPException(403, "Chỉ khách hàng sở hữu đơn hoặc quản trị viên mới có thể hủy đơn")

    if order.status in {"DELIVERED", "DELIVERING", "CANCELLED", "FAILED"}:
        raise HTTPException(409, f"Không thể hủy đơn hàng đang ở trạng thái {order.status}")

    for so in order.seller_orders:
        if so.status != "CANCELLED" and so.delivery and so.delivery.provider == "GRABEXPRESS":
            raise HTTPException(409, "LEGACY_GRAB_RECONCILIATION_REQUIRED")
        if so.delivery and cod.open_cash_handoff(so.delivery.job):
            raise HTTPException(409, "Cần đối soát tiền tài xế đã ứng cho shop trước khi hủy")
        if _cancellation_after_pickup(so):
            raise HTTPException(409, "Đơn hàng đã được lấy hoặc đang giao, không thể hủy")

    if order.payment and order.payment.method == "PAYOS":
        # A persisted attempt may be payable even if its link has not returned.
        # Verified terminal-unpaid observations already cancel under this same order lock.
        if not payos_schema_exists(db) or payos_attempt(db, order.id, lock=True):
            raise HTTPException(409, "Cần quản trị viên đối soát payOS trước khi hủy đơn có yêu cầu thanh toán.")
    _cancel_locked_order(db, order, user.id)
    db.commit()
    db.refresh(order)
    return order


def _cancel_locked_order(db: Session, order: Order, actor_id: int | None, *, payment_status="CANCELLED"):
    from app.services import payos_orders
    if payos_orders.guarded_pilot_order_allowed(db, order):
        if (order.status != 'PENDING_PAYMENT' or order.payment.status != 'PENDING'
                or any(parcel.delivery and parcel.delivery.job for parcel in order.seller_orders)):
            raise HTTPException(409, "Chỉ hủy đơn pilot chưa thanh toán và chưa tạo công việc giao.")
        db.info['payos_pilot_mutation_order_id'] = order.id
        db.info['payos_pilot_cancel_order_id'] = order.id
    else:
        commercial_cod.require_order(db, order.id)
    # Keep Driver workload updates serialized with assignment on another order.
    driver_ids = sorted({so.delivery.job.driver_id for so in order.seller_orders
                         if so.delivery and so.delivery.job and so.delivery.job.driver_id is not None})
    job_ids = sorted({so.delivery.job.id for so in order.seller_orders
                      if so.delivery and so.delivery.job})
    for job_id in job_ids:
        db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update()
                  .execution_options(populate_existing=True))
    for driver_id in driver_ids:
        db.scalar(select(DriverProfile).where(DriverProfile.id == driver_id).with_for_update()
                  .execution_options(populate_existing=True))
    previously_cancelled = {so.shop_id for so in order.seller_orders if so.status == "CANCELLED"}
    order.status = "CANCELLED"
    if order.payment:
        if order.payment.method == "WALLET" and order.payment.status in {"PAID", "PARTIALLY_REFUNDED"}:
            refund_to_wallet(db, user_id=order.customer_id, amount=order.payment.amount, order_id=order.id)
            order.payment.status = "REFUNDED"
            order.payment_status = "REFUNDED"
        elif order.payment.status in {"PENDING", "UNPAID"}:
            order.payment.status = payment_status
            order.payment_status = payment_status
        else:
            raise HTTPException(409, "Cần đối soát giao dịch trước khi hủy đơn")

    for so in order.seller_orders:
        so.status = "CANCELLED"
        if so.delivery:
            so.delivery.status = "CANCELLED"
            if so.delivery.job and so.delivery.job.status not in {"DELIVERED", "CANCELLED", "FAILED", "EXPIRED"}:
                if so.delivery.job.driver:
                    other_active = db.scalar(
                        select(DeliveryJob.id).where(
                            DeliveryJob.driver_id == so.delivery.job.driver_id,
                            DeliveryJob.id != so.delivery.job.id,
                            DeliveryJob.status.not_in(["DELIVERED", "CANCELLED", "FAILED", "EXPIRED"]),
                        ).limit(1)
                    )
                    if not other_active:
                        so.delivery.job.driver.status = "AVAILABLE"
                record_transition(db, so.delivery.job, "CANCELLED", actor_id, event_type="ORDER_CANCELLED")

    release_order_reservations(db, order, previously_cancelled)

    _release_cancelled_voucher(db, order)
    if loyalty_checkout.has_redemption(db, order.id):
        if order.payment and order.payment.status == "REFUNDED":
            commercial_loyalty.sync_spent_refunds(db, order)
        else:
            commercial_loyalty.Ledger(db, order.customer_id).finish_hold(order, capture=False)


def _demo_payment_order(db: Session, order_id: int, user: User, *, lock: bool = False) -> Order:
    if not settings.academic_demo:
        raise HTTPException(404, "Không tìm thấy thanh toán mô phỏng")
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng mới có thể thanh toán")
    query = select(Order).where(Order.id == order_id, Order.customer_id == user.id)
    order = db.scalar(query.with_for_update() if lock else query)
    if not order or not order.payment or order.payment.method != "DEMO":
        raise HTTPException(404, "Không tìm thấy thanh toán mô phỏng")
    return order


def _demo_payment_view(order: Order) -> dict:
    payment = order.payment
    status = {"PAID": "SUCCESS", "CANCELLED": "CANCELED"}.get(payment.status, payment.status)
    return {"status": status, "transaction_type": "DEMO", "order_id": order.id,
            "amount": str(payment.amount), "currency": "VND", "reference": payment.transaction_code}


@router.get("/orders/{order_id}/payments/demo")
def demo_payment_status(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _demo_payment_view(_demo_payment_order(db, order_id, user))


@router.post("/orders/{order_id}/payments/demo")
def finish_demo_payment(order_id: int, outcome: Annotated[Literal["SUCCESS", "FAILED", "CANCELED", "PENDING"], Body(embed=True)],
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    # A simulated gateway interaction uses the customer's session and origin, not a public callback.
    if not settings.academic_demo:
        raise HTTPException(404, "Không tìm thấy thanh toán mô phỏng")
    _acquire_sqlite_write_lock(db, "Another payment update is in progress")
    order = _demo_payment_order(db, order_id, user, lock=True)
    payment = order.payment
    status = _demo_payment_view(order)["status"]
    if status == outcome:
        return _demo_payment_view(order)
    if status != "PENDING" or order.status != "PENDING_PAYMENT" or payment.amount != order.total_amount:
        raise HTTPException(409, "Trạng thái thanh toán đã thay đổi")
    now = datetime.now(timezone.utc)
    if outcome == "SUCCESS":
        starts, _ = delivery_window(order.requested_delivery_date, order.requested_time_slot)
        if now >= starts:
            raise HTTPException(409, "Khung giao hàng đã bắt đầu. Hãy hủy thanh toán mô phỏng.")
        confirmed_at = now.replace(tzinfo=None)
        for parcel in order.seller_orders:
            if parcel.status != "PENDING" or not parcel.delivery:
                raise HTTPException(409, "Kiện hàng chưa sẵn sàng")
            parcel.status = "CONFIRMED"
            delivery = parcel.delivery
            if delivery.delivery_type in {"STANDARD", "SCHEDULED"}:
                delivery.sla_started_at = confirmed_at
                delivery.sla_deadline_at = confirmed_at + timedelta(minutes=120)
            ensure_delivery_job(db, delivery, user.id)
        payment.status = order.payment_status = "PAID"
        payment.paid_at = order.confirmed_at = confirmed_at
        order.status = "CONFIRMED"
    else:
        _cancel_locked_order(db, order, user.id, payment_status="FAILED" if outcome == "FAILED" else "CANCELLED")
    payment.transaction_code = f"DEMO-{order.id}"
    db.commit()
    return _demo_payment_view(order)

@router.get("/orders/{order_id}/delivery")
def get_order_deliveries(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.seller_orders).selectinload(SellerOrder.delivery).selectinload(Delivery.job).selectinload(DeliveryJob.driver),
            selectinload(Order.seller_orders).selectinload(SellerOrder.delivery).selectinload(Delivery.job).selectinload(DeliveryJob.events),
        )
        .where(Order.id == order_id)
    )
    if not order:
        raise HTTPException(404, "Order not found")
    authorized_seller_orders = order.seller_orders
    if user.role == "CUSTOMER":
        if order.customer_id != user.id:
            raise HTTPException(403, "Access forbidden")
    elif user.role == "SELLER":
        seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
        authorized_seller_orders = [so for so in order.seller_orders if seller and so.seller_id == seller.id]
        if not authorized_seller_orders:
            raise HTTPException(403, "Access forbidden")
    elif user.role != "ADMIN":
        raise HTTPException(403, "Access forbidden")

    deliveries = []
    for so in authorized_seller_orders:
        if so.delivery:
            deliveries.append(DeliveryOut.model_validate(so.delivery))
    return {
        "order_id": order.id,
        "order_status": order.status,
        "delivery_type": order.delivery_type,
        "requested_delivery_date": order.requested_delivery_date,
        "requested_time_slot": order.requested_time_slot,
        "deliveries": deliveries,
    }

@router.get("/seller/orders", response_model=list[SellerOrderManageOut])
def seller_orders(user:User=Depends(current_user), db:Session=Depends(get_db)):
    seller=_seller_for_user(user,db)
    rows=db.scalars(select(SellerOrder).options(
        selectinload(SellerOrder.order),
        selectinload(SellerOrder.order).selectinload(Order.payment),
        selectinload(SellerOrder.delivery),
        selectinload(SellerOrder.delivery).selectinload(Delivery.job),
        selectinload(SellerOrder.delivery).selectinload(Delivery.job).selectinload(DeliveryJob.events),
    ).where(SellerOrder.seller_id==seller.id).order_by(SellerOrder.id.desc())).all()
    out=[]
    eligible = operations_capabilities.eligible_orders(db, [row.order for row in rows])
    settlements = dict(db.execute(select(SellerSettlement.seller_order_id, SellerSettlement.seller_net)
        .join(SellerOrder, SellerOrder.id == SellerSettlement.seller_order_id)
        .where(SellerOrder.seller_id == seller.id)).all()) if settings.commercial_live else {}
    from app.api.commercial_mis import parcel_sla
    for so in rows:
        order=so.order
        items=db.scalars(select(OrderItem).where(OrderItem.order_id==order.id, OrderItem.seller_id==seller.id, OrderItem.shop_id==so.shop_id).order_by(OrderItem.id)).all()
        customer=db.get(User,order.customer_id)
        cod_report = None
        job = so.delivery.job if so.delivery else None
        if job:
            events = db.scalars(select(DeliveryEvent).where(
                DeliveryEvent.delivery_job_id == job.id,
                DeliveryEvent.event_type.in_([cod.SELLER_RECEIPT, cod.COLLECTION, cod.REVIEW]),
            ).order_by(DeliveryEvent.id.desc())).all()
            reports = [event for event in events if (event.event_type == cod.SELLER_RECEIPT or
                       (event.event_type == cod.COLLECTION and cod.report_kind(event) == "LEGACY_COLLECTION"))
                       and int((event.metadata_json or {}).get("seller_order_id", 0)) == so.id]
            if reports:
                report = reports[0]
                review = next((event for event in events if event.event_type == "COD_COLLECTION_REVIEWED"
                               and int((event.metadata_json or {}).get("report_event_id", 0)) == report.id), None)
                review_metadata = review.metadata_json or {} if review else {}
                cod_report = {
                    "report_id": report.id,
                    "kind": cod.report_kind(report),
                    "status": "PENDING" if not review else ("APPROVED" if review_metadata.get("approved") else "REJECTED"),
                    "outcome": (report.metadata_json or {}).get("outcome"),
                    "amount": (report.metadata_json or {}).get("amount"),
                    "review_reason": review_metadata.get("reason"),
                    "reviewed_at": review.created_at if review else None,
                    "note": (report.metadata_json or {}).get("note"),
                    "evidence_url": f"/api/v1/seller/cod-reports/{report.id}/evidence"
                                    if (report.metadata_json or {}).get("evidence_file_path") else None,
                }
        delivery_view = DeliveryOut.model_validate(so.delivery) if so.delivery else None
        if delivery_view and delivery_view.job and job:
            delivery_view.job.cod = cod.job_cod(job)
        out.append(SellerOrderManageOut(
            id=so.id, fulfillment_method=so.fulfillment_method, order_id=order.id, order_code=order.order_code, shop_id=so.shop_id, shop_name=so.shop.name if so.shop else "Shop",
            customer_name=customer.full_name if customer else "Khách hàng",
            customer_phone=order.recipient_phone, subtotal=so.subtotal, commission_amount=so.commission_amount, seller_payout=so.seller_payout, status=so.status,
            requested_delivery_date=order.requested_delivery_date, requested_time_slot=order.requested_time_slot, shipping_address=order.shipping_address,
            shipping_city=order.shipping_city, shipping_district=order.shipping_district, delivery=delivery_view,
            payment_method=order.payment.method if order.payment else None,
            payment_status=order.payment.status if order.payment else None, settled_revenue=settlements.get(so.id),
            sla=parcel_sla(so.delivery, so.status, _legacy_utc_now()) if settings.commercial_live else None,
            cod_collection_report=cod_report,
            operations=operations_capabilities.for_parcel(so, user, eligible),
            created_at=order.created_at,
            items=[SellerOrderItemManageOut(product_name=i.product_name,variant_name=i.variant_name,quantity=i.quantity,unit_price=i.unit_price,line_total=i.line_total,option_summary=i.option_summary) for i in items]
        ))
    return out

@router.get("/seller/ai/insights")
def seller_ai_insights(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Explainable, live-data copilot for the Seller Center.

    Returns structured, severity-ranked suggestions (each with an action target)
    so the dashboard can poll it frequently and always show fresh guidance.
    """
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    seller = _seller_for_user(user, db)
    now = _legacy_utc_now()
    local_now = now + timedelta(hours=7)
    shop_ids = list(db.scalars(select(Shop.id).where(Shop.seller_id == seller.id)).all())
    shop = db.scalar(select(Shop).where(Shop.seller_id == seller.id).order_by(Shop.id.asc()))
    products = list(db.scalars(
        select(Product).options(selectinload(Product.variants))
        .where(Product.shop_id.in_(shop_ids), Product.status == "ACTIVE")
    ).all()) if shop_ids else []

    low_stock, out_of_stock, missing_variants, missing_images = [], [], [], []
    missing_description = 0
    for product in products:
        active_variants = [v for v in product.variants if v.is_active]
        if settings.commercial_live and any(v.availability_type in {"PRE_ORDER", "MADE_TO_ORDER"} for v in active_variants):
            stock_variants = []
        else:
            stock_variants = active_variants
        available = sum(max(0, int(sellable_stock(v, _business_today()) or 0)) for v in stock_variants)
        entry = {"product_id": product.id, "product_name": product.name, "available": available}
        if not active_variants:
            missing_variants.append(product.name)
        elif stock_variants and available <= 0:
            out_of_stock.append(entry)
        elif stock_variants and available <= 5:
            low_stock.append(entry)
        if not product.image_url and not (product.image_urls or []):
            missing_images.append(product.name)
        if not (product.description or "").strip():
            missing_description += 1
    if settings.commercial_live:
        from app.api.commercial_mis import sold_products

        products_sold = sold_products(db, SellerOrder.seller_id == seller.id)[:5]
        top_products = [{"product_id": row["product_id"], "product_name": row["product_name"],
                         "quantity_sold": row["units"], "revenue": row["sales_vnd"]} for row in products_sold]
    else:
        sales = db.execute(
            select(OrderItem.product_id, OrderItem.product_name, func.sum(OrderItem.quantity), func.sum(OrderItem.line_total))
            .join(SellerOrder, and_(SellerOrder.order_id == OrderItem.order_id,
                                    SellerOrder.seller_id == OrderItem.seller_id,
                                    SellerOrder.shop_id == OrderItem.shop_id))
            .where(OrderItem.seller_id == seller.id, SellerOrder.status != "CANCELLED")
            .group_by(OrderItem.product_id, OrderItem.product_name)
            .order_by(func.sum(OrderItem.quantity).desc()).limit(5)
        )
        top_products = [{"product_id": pid, "product_name": name, "quantity_sold": int(quantity or 0),
                         "revenue": str(rev or 0)} for pid, name, quantity, rev in sales]
    sold_ids = {item["product_id"] for item in top_products if item["product_id"] is not None}
    unread = db.scalar(
        select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id)
        .join(Shop, Shop.id == Conversation.shop_id)
        .where(Shop.seller_id == seller.id, Message.sender_id != user.id, Message.read_at.is_(None))
    ) or 0

    def _slot_deadline(day, slot):
        try:
            end = (slot or "").split("-")[-1].strip()
            hh, mm = end.split(":")
            return datetime(day.year, day.month, day.day, int(hh), int(mm))
        except Exception:
            return None

    seller_orders = list(db.scalars(
        select(SellerOrder).options(selectinload(SellerOrder.order))
        .where(SellerOrder.seller_id == seller.id)
        .order_by(SellerOrder.id.desc())
    ).all())
    revenue = Decimal("0"); subtotal_sum = Decimal("0"); revenue_by_day = {}
    delivered_orders = 0; cancelled_orders = 0; pending_action = 0; in_progress = 0
    overdue_orders = []; upcoming_orders = []
    for so in seller_orders:
        status = (so.status or "").upper()
        if status == "CANCELLED":
            cancelled_orders += 1
            continue
        if settings.commercial_live and status in {"FAILED", "EXPIRED", "RETURNED"}:
            continue
        revenue += Decimal(str(so.seller_payout or 0))
        subtotal_sum += Decimal(str(so.subtotal or 0))
        if status == "DELIVERED":
            delivered_orders += 1
        else:
            in_progress += 1
        if status in ({"CONFIRMED"} if settings.commercial_live else {"CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP"}):
            pending_action += 1
        order = so.order
        if order and status not in {"DELIVERED", "FAILED", "EXPIRED"}:
            deadline = _slot_deadline(order.requested_delivery_date, order.requested_time_slot)
            if deadline and deadline < local_now:
                overdue_orders.append(so)
            elif deadline and deadline <= local_now + timedelta(hours=48):
                upcoming_orders.append(so)
        if order and not settings.commercial_live:
            if order.created_at and order.created_at >= now - timedelta(days=7):
                day_key = order.created_at.date().isoformat()
                revenue_by_day[day_key] = revenue_by_day.get(day_key, Decimal("0")) + Decimal(str(so.seller_payout or 0))
    if settings.commercial_live:
        revenue = Decimal("0")
        start_day = local_now.date() - timedelta(days=6)
        for seller_net, recorded_at in db.execute(
            select(SellerSettlement.seller_net, SellerSettlement.created_at)
            .join(SellerOrder, SellerOrder.id == SellerSettlement.seller_order_id)
            .where(SellerOrder.seller_id == seller.id)
        ):
            revenue += seller_net
            day = (recorded_at + timedelta(hours=7)).date()
            if start_day <= day <= local_now.date():
                day_key = day.isoformat()
                revenue_by_day[day_key] = revenue_by_day.get(day_key, Decimal("0")) + seller_net
    total_orders = len(seller_orders)
    counted_order_value = total_orders - cancelled_orders
    average_order_value = (subtotal_sum / counted_order_value) if counted_order_value else Decimal("0")
    delivery_rate = round(100 * delivered_orders / total_orders, 1) if total_orders else 0.0
    delivery_metrics = None
    if settings.commercial_live:
        from app.api.commercial_mis import delivery_kpis

        delivery_metrics, seller_alerts = delivery_kpis(db, seller.id)
        delivery_rate = delivery_metrics["delivery_success_pct"]
        overdue_orders = [row for row in seller_alerts if row["sla_status"] == "OVERDUE"]
        revenue_by_day = {(start_day + timedelta(days=offset)).isoformat():
                          revenue_by_day.get((start_day + timedelta(days=offset)).isoformat(), Decimal(0))
                          for offset in range(7)}
    cancellation_rate = round(100 * cancelled_orders / total_orders, 1) if total_orders else 0.0
    recommendations = []
    def _add(rec_id, severity, category, title, detail, tab, action):
        recommendations.append({
            "id": rec_id, "severity": severity, "category": category,
            "title": title, "detail": detail, "action_label": action, "action_tab": tab,
        })

    if overdue_orders and settings.commercial_live:
        first = overdue_orders[0]
        _add("overdue", "critical", "orders", f"{first['order_code']} quá hạn {first['sla_minutes']} phút",
             f"Kiện #{first['seller_order_id']}, tiền hàng {Decimal(first['goods_vnd']):,.0f} VND. Kiểm tra bàn giao và báo điều phối.",
             "orders", "Mở hồ sơ sự cố")
        recommendations[-1]["parcel_id"] = first["seller_order_id"]
    elif overdue_orders:
        first_order = overdue_orders[0].order if overdue_orders else None
        customer = getattr(first_order, "recipient_name", None) or "khách"
        _add("overdue", "critical", "orders", f"{len(overdue_orders)} đơn trễ hạn cam kết",
             f"Đơn gần nhất ({customer}) đã quá khung giờ giao. Xử lý ngay để tránh hệ thống tự hủy.", "orders", "Xử lý ngay")
    if pending_action:
        _add("pending", "warning", "orders", f"{pending_action} đơn chờ bạn xác nhận",
             "Chuyển sang Đang chuẩn bị/Sẵn sàng giao để giữ đúng cam kết thời gian.", "orders", "Mở đơn hàng")
    if upcoming_orders:
        _add("upcoming", "info", "orders", f"{len(upcoming_orders)} đơn cần giao trong 48 giờ tới",
             "Kiểm tra hoa, phụ kiện và lịch giao để chuẩn bị trước.", "orders", "Xem lịch giao")
    if out_of_stock:
        _add("out-of-stock", "critical", "inventory", f"{len(out_of_stock)} sản phẩm đã hết hàng",
             f"Ví dụ: {out_of_stock[0]['product_name']}. Khách không thể đặt cho tới khi bổ sung tồn kho.", "inventory", "Bổ sung kho")
    if low_stock:
        _add("low-stock", "warning", "inventory", f"{len(low_stock)} sản phẩm sắp hết hàng",
             f"{low_stock[0]['product_name']} còn {low_stock[0]['available']} sản phẩm — nhập thêm lô để không mất đơn.", "inventory", "Nhập lô mới")
    if missing_variants:
        _add("no-variant", "warning", "inventory", f"{len(missing_variants)} sản phẩm chưa có biến thể",
             "Sản phẩm thiếu biến thể sẽ không thể đặt. Thêm ít nhất một biến thể (số bông/kích thước).", "products", "Thêm biến thể")
    if missing_images:
        _add("no-image", "opportunity", "marketing", f"{len(missing_images)} sản phẩm chưa có ảnh thật",
             "Ảnh thật giúp tăng tỉ lệ chốt đơn — thêm tối thiểu 3 ảnh cho mỗi sản phẩm chủ lực.", "products", "Cập nhật ảnh")
    if missing_description:
        _add("no-copy", "opportunity", "marketing", f"{missing_description} sản phẩm thiếu mô tả",
             "Dùng nút “AI viết mô tả” trong trình soạn sản phẩm để tạo mô tả hấp dẫn trong vài giây.", "products", "Viết mô tả")
    if unread:
        _add("unread", "warning", "service", f"{int(unread)} tin nhắn chưa trả lời",
             "Phản hồi trong 5–10 phút đầu giúp tăng đáng kể khả năng chốt đơn.", "messages", "Mở hộp thư")
    missing_profile = []
    if shop:
        if not (shop.delivery_radius_km or 0): missing_profile.append("bán kính giao")
        if not (shop.opening_time and shop.closing_time): missing_profile.append("giờ mở/đóng cửa")
        if not (shop.service_area or "").strip(): missing_profile.append("khu vực giao hàng")
        if not (shop.address or "").strip(): missing_profile.append("địa chỉ shop")
    if missing_profile:
        _add("profile", "warning", "profile", "Hoàn thiện hồ sơ shop",
             "Còn thiếu: " + ", ".join(missing_profile) + ". Thông tin đầy đủ giúp tính phí và khả năng giao chính xác.", "shop", "Cập nhật shop")
    if top_products:
        _add("top-product", "opportunity", "marketing", f"Đẩy mạnh sản phẩm bán chạy: {top_products[0]['product_name']}",
             f"Đã bán {top_products[0]['quantity_sold']} sản phẩm — ghim lên đầu shop và ưu tiên tồn kho.", "products", "Xem sản phẩm")
    dead_stock = [p.name for p in products if p.variants and p.id not in sold_ids]
    if dead_stock:
        _add("dead-stock", "opportunity", "marketing", f"{len(dead_stock)} sản phẩm chưa phát sinh đơn",
             f"Thử combo, mã giảm giá hoặc cập nhật ảnh cho: {', '.join(dead_stock[:3])}.", "products", "Làm mới sản phẩm")
    if cancellation_rate >= 20:
        _add("cancel-rate", "warning", "orders", f"Tỉ lệ hủy đơn {cancellation_rate}%",
             "Kiểm tra nguyên nhân (tồn kho, công suất giao, xác nhận chậm) để giảm hủy.", "orders", "Phân tích")
    if total_orders == 0:
        _add("first-order", "info", "marketing", "Chưa có đơn hàng nào",
             "Hoàn thiện ảnh, giá, mô tả và chia sẻ shop để có đơn đầu tiên.", "shop", "Hoàn thiện shop")
    if not recommendations:
        _add("all-good", "good", "orders", "Vận hành đang ổn định",
             "Không có cảnh báo nổi bật. Tiếp tục cập nhật ảnh thật và năng lực giao nhanh cho biến thể.", "products", "Tối ưu thêm")
    _severity_order = {"critical": 0, "warning": 1, "opportunity": 2, "info": 3, "good": 4}
    recommendations.sort(key=lambda item: _severity_order.get(item["severity"], 5))

    return {
        "generated_at": now.isoformat() + "Z",
        "summary": f"Phân tích {len(products)} sản phẩm, {total_orders} đơn hàng và {int(unread)} tin nhắn chưa đọc.",
        "recommendations": recommendations,
        "metrics": {
            "total_orders": total_orders,
            "delivered_orders": delivered_orders,
            "cancelled_orders": cancelled_orders,
            "pending_orders": pending_action,
            "in_progress_orders": in_progress,
            "overdue_orders": len(overdue_orders),
            "upcoming_orders": len(upcoming_orders),
            "revenue": str(revenue),
            "average_order_value": str(average_order_value),
            "delivery_rate": delivery_rate, "delivery_metrics": delivery_metrics,
            "cancellation_rate": cancellation_rate,
            "unread_messages": int(unread),
            "active_products": len(products),
            "low_stock_count": len(low_stock),
            "out_of_stock_count": len(out_of_stock),
        },
        "revenue_7d": [{"date": day, "revenue": str(value)} for day, value in sorted(revenue_by_day.items())],
        "low_stock": low_stock[:8],
        "out_of_stock": out_of_stock[:8],
        "top_products": top_products,
        "unread_messages": int(unread),
        "total_orders": total_orders,
        "delivered_orders": delivered_orders,
        "revenue": str(revenue),
    }

@router.get("/admin/summary")
def admin_summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    total_users = db.scalar(select(func.count(User.id))) or 0
    total_sellers = db.scalar(select(func.count(Seller.id))) or 0
    active_sellers = db.scalar(
        select(func.count(Seller.id))
        .join(User, Seller.user_id == User.id)
        .where(User.status == "ACTIVE")
    ) or 0
    total_orders = db.scalar(select(func.count(Order.id))) or 0
    order_payment_state = func.upper(func.coalesce(Order.payment_status, ""))
    payment_state = func.upper(func.coalesce(Payment.status, ""))
    verified_paid_pair = and_(order_payment_state == VERIFIED_PAID_STATUS, payment_state == VERIFIED_PAID_STATUS)
    expected_pending_pair = and_(order_payment_state == EXPECTED_UNPAID_STATUS, payment_state == EXPECTED_PENDING_STATUS)
    payment_status_review_orders = db.scalar(
        select(func.count(Order.id))
        .outerjoin(Payment, Payment.order_id == Order.id)
        .where(not_(or_(verified_paid_pair, expected_pending_pair)))
    ) or 0
    verified_paid_orders = db.scalar(
        select(func.count(Order.id)).join(Payment, Payment.order_id == Order.id)
        .where(verified_paid_pair)
    ) or 0
    completed_paid_orders = db.scalar(
        select(func.count(Order.id)).join(Payment, Payment.order_id == Order.id)
        .where(Order.status == COMPLETED_ORDER_STATUS, verified_paid_pair)
    ) or 0
    paid_not_completed_orders = db.scalar(
        select(func.count(Order.id)).join(Payment, Payment.order_id == Order.id)
        .where(Order.status != COMPLETED_ORDER_STATUS, verified_paid_pair)
    ) or 0
    monetary_metrics = calculate_monetary_metrics([], expected_currency_code=None)
    if settings.commercial_live:
        # Commercial checkout, payment and ledger amounts are denominated in VND.
        goods_by_order = db.execute(select(
            SellerOrder.order_id, func.sum(func.coalesce(SellerSettlement.goods, SellerOrder.subtotal)),
        ).join(Payment, Payment.order_id == SellerOrder.order_id)
         .outerjoin(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
         .where(Payment.method.in_(("COD", "PAYOS", "WALLET")))
         .group_by(SellerOrder.order_id))
        monetary_metrics = calculate_monetary_metrics(
            [{"order_id": order_id, "amount": amount, "currency_code": "VND"}
             for order_id, amount in goods_by_order], expected_currency_code="VND",
        )
    delivered = db.scalar(
        select(func.count(Order.id)).where(Order.status == "DELIVERED")
    ) or 0
    cancelled = db.scalar(
        select(func.count(Order.id)).where(Order.status == "CANCELLED")
    ) or 0
    pending_orders = db.scalar(
        select(func.count(Order.id)).where(Order.status.in_(["PENDING", "PENDING_PAYMENT", "CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP"]))
    ) or 0
    express_orders = db.scalar(select(func.count(Order.id)).where(Order.delivery_type == "EXPRESS")) or 0
    top_product_rows = db.execute(
        select(OrderItem.order_id, OrderItem.product_id, OrderItem.product_name, OrderItem.quantity)
        .join(Order, Order.id == OrderItem.order_id)
        .join(Payment, Payment.order_id == Order.id)
        .where(Order.status == COMPLETED_ORDER_STATUS, verified_paid_pair)
    ).all()
    top_products = aggregate_top_products(
        [
            {
                "order_id": row[0],
                "product_id": row[1],
                "product_name": row[2],
                "quantity": row[3],
            }
            for row in top_product_rows
        ],
        None,
    )
    if settings.commercial_live:
        from app.api.commercial_mis import sold_products

        top_products = [{"product_id": row["product_id"], "product_name": row["product_name"],
                         "quantity": row["units"]} for row in sold_products(db)[:5]]
    delivery_metrics = None
    sla_alerts = []
    if settings.commercial_live:
        from app.api.commercial_mis import delivery_kpis

        delivery_metrics, sla_alerts = delivery_kpis(db)
    now_utc = _legacy_utc_now()
    sla_risk_deliveries = sum(delivery_metrics["sla_counts"][key] for key in ("AT_RISK", "OVERDUE")) if delivery_metrics else db.scalar(
        select(func.count(Delivery.id)).where(
            Delivery.status.not_in(["DELIVERED", "CANCELLED"]),
            Delivery.sla_deadline_at.is_not(None),
            Delivery.sla_deadline_at <= now_utc,
        )
    ) or 0
    routing_review_deliveries = db.scalar(
        select(func.count(Delivery.id)).where(Delivery.status == "ROUTING_REVIEW")
    ) or 0
    logistics_alerts = []
    if sla_risk_deliveries:
        logistics_alerts.append(("sla_breach_risk", f"Có {sla_risk_deliveries} chuyến giao đã chạm hoặc quá hạn giao cần điều phối ngay. Express tính 120 phút từ xác nhận; Standard tính theo hạn khung giờ đã đặt."))
    if routing_review_deliveries:
        logistics_alerts.append(("routing_review", f"Có {routing_review_deliveries} kiện hàng cần Admin rà soát lại tọa độ giao nhận."))
    if pending_orders:
        logistics_alerts.append(("pending_orders", f"Cần theo dõi {pending_orders} đơn đang chờ xử lý để tránh trễ giao."))
    if total_orders and express_orders / total_orders >= 0.5:
        logistics_alerts.append(("express_share", "Tỷ trọng đơn giao nhanh cao. Cần kiểm tra công suất của shop và bên giao hàng theo khu vực."))
    if cancelled:
        logistics_alerts.append(("cancelled_orders", f"Có {cancelled} đơn đã hủy. Cần kiểm tra cửa hàng, tồn kho và bước đặt đơn."))
    priority = academic_gemini.logistics_priority(tuple(key for key, _ in logistics_alerts),
                                                  total=total_orders, pending=pending_orders,
                                                  express=express_orders, cancelled=cancelled)
    if priority is not None:
        logistics_alerts.insert(0, logistics_alerts.pop(priority))
    ai_recommendations = [message for _, message in logistics_alerts] or ["Chưa có cảnh báo vận hành nổi bật từ dữ liệu hiện tại."]
    return {
        "total_users": total_users,
        "total_sellers": total_sellers,
        "active_sellers": active_sellers,
        "total_orders": total_orders,
        "gmv": monetary_metrics["gmv"],
        "delivered_orders": delivered,
        "delivery_metrics": delivery_metrics, "sla_alerts": sla_alerts,
        "cancelled_orders": cancelled,
        "average_order_value": monetary_metrics["average_order_value"],
        "pending_orders": pending_orders,
        "express_orders": express_orders,
        "verified_paid_orders": verified_paid_orders,
        "completed_paid_orders": completed_paid_orders,
        "paid_not_completed_orders": paid_not_completed_orders,
        "payment_status_review_orders": payment_status_review_orders,
        "monetary_metrics_available": monetary_metrics["available"],
        "monetary_metrics_unavailable_reason": monetary_metrics["reason"],
        "top_products_unavailable_reason": (
            "Eligible order item is missing a valid product ID, name, or positive quantity."
            if top_products is None
            else None
        ),
        "ai_recommendations": ai_recommendations,
        "logistics_copilot_mode": "gemini_priority" if priority is not None else "rules",
        "top_products": (
            [dict(item, revenue=None) for item in top_products]
            if top_products is not None
            else None
        ),
    }


@router.get("/admin/users")
def admin_list_users(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    users = db.scalars(select(User).order_by(User.id.desc())).all()
    return [
        {
            "id": u.id,
            "full_name": u.full_name,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "created_at": u.created_at,
        }
        for u in users
    ]


@router.get("/admin/shops")
def admin_list_shops(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    shops = db.scalars(select(Shop).options(selectinload(Shop.seller).selectinload(Seller.user)).order_by(Shop.id.desc())).all()
    return [
        {
            "id": s.id,
            "code": s.code,
            "name": s.name,
            "seller_name": s.seller.user.full_name if s.seller and s.seller.user else (s.seller.business_name if s.seller else ""),
            "city": s.city,
            "district": s.district,
            "status": s.status,
            "hourly_delivery_capacity": s.hourly_delivery_capacity,
            "express_enabled": s.express_enabled,
        }
        for s in shops
    ]


@router.get("/admin/orders")
def admin_list_orders(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    orders = db.scalars(
        select(Order)
        .options(
            selectinload(Order.payment),
            selectinload(Order.seller_orders).selectinload(SellerOrder.shop),
            selectinload(Order.seller_orders).selectinload(SellerOrder.delivery).selectinload(Delivery.job).selectinload(DeliveryJob.events),
        )
        .order_by(Order.id.desc())
        .limit(200)
    ).all()
    user_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_([o.customer_id for o in orders] or [-1]))).all()}
    eligible = operations_capabilities.eligible_orders(db, orders)
    pilot_reconcile_id = limited_payos.reconcile_order_id(db, user)
    return [
        {
            "id": o.id,
            "order_code": o.order_code,
            "customer_name": user_map.get(o.customer_id) or o.recipient_name,
            "total_amount": o.total_amount,
            "delivery_fee": o.delivery_fee,
            "status": o.status,
            "payment_status": o.payment_status,
            "payment_method": o.payment.method if o.payment else "COD",
            "paid_at": o.payment.paid_at if o.payment else None,
            "delivered_at": (max(parcel.delivery.job.delivered_at for parcel in o.seller_orders)
                             if o.seller_orders and all(parcel.status == 'DELIVERED' and parcel.delivery
                                                        and parcel.delivery.job and parcel.delivery.job.delivered_at
                                                        for parcel in o.seller_orders) else None),
            "delivery_type": o.delivery_type,
            "requested_delivery_date": o.requested_delivery_date,
            "requested_time_slot": o.requested_time_slot,
            "shipping_address": o.shipping_address,
            "shipping_city": o.shipping_city,
            "shipping_district": o.shipping_district,
            "created_at": o.created_at,
            "operations": operations_capabilities.for_order(o, user, eligible) | {
                "can_reconcile_limited_payos": o.id == pilot_reconcile_id,
            },
        }
        for o in orders
    ]

def _locked_parcel(db: Session, parcel_id: int, seller: Seller | None) -> SellerOrder:
    _acquire_sqlite_write_lock(db, "Another parcel update is in progress")
    target = select(SellerOrder.order_id).where(SellerOrder.id == parcel_id)
    if seller is not None:
        target = target.where(SellerOrder.seller_id == seller.id)
    parent_id = db.scalar(select(Order.id).where(Order.id == target.scalar_subquery()).with_for_update())
    if parent_id is None:
        raise HTTPException(404, "Seller order not found")
    parcel = db.scalar(select(SellerOrder).where(SellerOrder.id == parcel_id,
                                                 SellerOrder.order_id == parent_id).with_for_update())
    if parcel is None:
        raise HTTPException(404, "Seller order not found")
    commercial_cod.require_fulfillment_order(db, parent_id)
    if parcel.fulfillment_method!='INTERNAL':raise HTTPException(409,'Kiện qua hãng dùng quy trình vận chuyển ngoài, không dùng Driver/COD nội bộ.')
    return parcel


@router.patch("/seller/orders/{seller_order_id}/status")
def update_seller_order(seller_order_id:int,status:str,user:User=Depends(current_user),db:Session=Depends(get_db)):
    if user.role!="SELLER":
        raise HTTPException(403,"Seller role required")
    if status.upper() == "CANCELLED":
        result = cancel_seller_order_delivery(seller_order_id, user, db)
        return {"message": "updated", "seller_order_id": seller_order_id, "status": "CANCELLED",
                "order_status": result["order_status"]}
    so = _locked_parcel(db, seller_order_id, _seller_for_user(user, db))
    if dispatch_cutoff.waiting(so.delivery.job if so.delivery else None) and dispatch_cutoff.dispatch_closed(so.delivery):
        raise HTTPException(409, "Đã đến hạn dừng chuẩn bị và điều phối kiện này.")
    if so.delivery and dispatch_cutoff.stopped_event(so.delivery.job):
        raise HTTPException(409, "Kiện đã dừng giao và cần đối soát.")
    if so.order.payment and so.order.payment.method == "PAYOS" and so.order.payment.status != "PAID":
        raise HTTPException(409, "PAYOS_PAYMENT_REQUIRED")
    if so.order.payment and so.order.payment.method == "DEMO" and so.order.payment.status != "PAID":
        raise HTTPException(409, "DEMO_PAYMENT_REQUIRED")
    if so.delivery and so.delivery.status == ROUTING_REVIEW:
        raise HTTPException(409, "PAYOS_ROUTING_REVIEW_REQUIRED")

    normalized_status = status.upper()
    if normalized_status == "READY_FOR_PICKUP":
        normalized_status = "READY"

    if so.delivery and so.delivery.provider == "GRABEXPRESS":
        raise HTTPException(409, "LEGACY_GRAB_RECONCILIATION_REQUIRED")
    if normalized_status in {"DELIVERING", "DELIVERED"}:
        raise HTTPException(409, "DELIVERY_DRIVER_WORKFLOW_REQUIRED")
    allowed = {"CONFIRMED", "PREPARING", "READY"}
    if normalized_status not in allowed:
        raise HTTPException(400,"Invalid status")
    if so.status == normalized_status:
        if settings.commercial_live:
            from app.services import merchant_sla
            if merchant_sla.acknowledge(so,normalized_status,_legacy_utc_now(),user.id):
                db.commit()
        return {"message": "unchanged", "seller_order_id": so.id, "status": so.status, "order_status": so.order.status}
    if normalized_status == "READY" and is_payos_delivery(so.delivery):
        job = ensure_delivery_job(db, so.delivery, user.id)
        if not dispatch_pickup_verified(db, job, so.delivery):
            so.delivery.status = ROUTING_REVIEW
            db.commit()
            raise HTTPException(409, "PAYOS_ROUTING_REVIEW_REQUIRED")
    try:
        update_order_status(so, normalized_status)
        so.status = normalized_status
        if settings.commercial_live:
            from app.services import merchant_sla
            merchant_sla.acknowledge(so,normalized_status,_legacy_utc_now(),user.id)
        if so.delivery:
            mapping={
                "CONFIRMED":"SCHEDULED",
                "PREPARING":"PREPARING",
                "READY":"WAITING_FOR_DRIVER",
            }
            so.delivery.status = mapping[normalized_status]
            if normalized_status == "READY":
                # Assignment reloads the parcel and delivery with populate_existing.
                db.flush()
                job = ensure_delivery_job(db, so.delivery, user.id)
                begin_driver_search(db, job, user.id, _road_distance_provider())
        db.flush()
        all_statuses=[x.status for x in db.scalars(select(SellerOrder).where(SellerOrder.order_id==so.order_id)).all()]
        order = so.order
        if order:
            aggregate_status = aggregate_order_status(all_statuses)
            if aggregate_status:
                order.status = aggregate_status

        db.commit()
        if so.delivery and so.delivery.job:
            _publish_delivery_update(so.delivery.job)
        return {"message": "updated", "seller_order_id": so.id, "status": normalized_status, "order_status": order.status if order else None}
    except InvalidOrderTransitionError as exc:
        db.rollback()
        raise HTTPException(409, f"Không thể chuyển đơn từ {exc.current} sang {exc.next}. Hãy cập nhật theo đúng trình tự.")

@router.post("/seller/orders/{seller_order_id}/delivery/cancel")
def cancel_seller_order_delivery(seller_order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "SELLER" and user.role != "ADMIN":
        raise HTTPException(403, "Seller or Admin role required")
    if settings.commercial_live and user.role == "SELLER":
        raise HTTPException(403, "Nhà bán cần gửi yêu cầu hủy để Admin xét duyệt")
    if settings.commercial_live:
        raise HTTPException(409, "Mở yêu cầu đơn hàng để hủy hoặc lập hồ sơ hoàn theo kênh thanh toán")
    seller = _seller_for_user(user, db) if user.role == "SELLER" else None
    so = _locked_parcel(db, seller_order_id, seller)
    order = so.order
    _cancel_parcel(db, order, so, user.id, "SELLER_CANCELLED")
    db.commit()
    if so.delivery and so.delivery.job:
        _publish_delivery_update(so.delivery.job)
    return {"message": "cancelled", "seller_order_id": so.id, "delivery_status": "CANCELLED", "order_status": order.status}


def _cancel_parcel(db: Session, order: Order, so: SellerOrder, actor_id: int | None, event_type: str, *, reason=None, refund_already_recorded=False):
    """Release one locked parcel, its reservations and eligible payment in the caller's transaction."""
    commercial_cod.require_order(db, order.id)
    if so.delivery and so.delivery.job:
        db.scalar(select(DeliveryJob).where(DeliveryJob.id == so.delivery.job.id).with_for_update()
                  .execution_options(populate_existing=True))
    if so.delivery and so.delivery.job and so.delivery.job.driver_id is not None:
        db.scalar(select(DriverProfile).where(DriverProfile.id == so.delivery.job.driver_id).with_for_update()
                  .execution_options(populate_existing=True))
    if so.status in {"DELIVERED", "CANCELLED"}:
        raise HTTPException(409, f"Seller order is already {so.status}")
    if (settings.commercial_live and not refund_already_recorded and so.delivery and so.delivery.job
            and attempts.pending_cancellation(db, so.delivery.job)):
        raise HTTPException(409, "Kiện có hồ sơ hủy trả trước đang chờ đối soát")
    if so.delivery and so.delivery.provider == "GRABEXPRESS" and event_type != "PROVIDER_CANCELLED":
        raise HTTPException(409, "LEGACY_GRAB_RECONCILIATION_REQUIRED")
    if so.delivery and cod.open_cash_handoff(so.delivery.job):
        raise HTTPException(409, "Cần đối soát tiền tài xế đã ứng cho shop trước khi hủy")
    if _cancellation_after_pickup(so):
        raise HTTPException(409, "Delivery is already in progress, cannot cancel")

    payment = order.payment
    if payment and payment.method == "PAYOS" and not refund_already_recorded:
        raise HTTPException(409, "PAYOS_REFUND_RECONCILIATION_REQUIRED")
    if payment and payment.method == "COD" and loyalty_checkout.has_redemption(db, order.id):
        collected = cod.confirmed_collections(db, order.id).get(so.id, 0)
        if collected and not refund_already_recorded:
            raise HTTPException(409, "Cần đối soát tiền COD của kiện trước khi hủy")
        if not collected or collected < so.subtotal + so.delivery.delivery_fee:
            loyalty_checkout.close_parcel(db, order, so.id, capture=False)
    if payment and payment.method == "DEMO" and payment.status != "PAID":
        raise HTTPException(409, "DEMO_PAYMENT_REQUIRED")
    if payment and payment.method == "WALLET" and not refund_already_recorded:
        if payment.status not in {"PAID", "PARTIALLY_REFUNDED"}:
            raise HTTPException(409, "Cần đối soát thanh toán ví trước khi hủy kiện")
        if not so.delivery:
            raise HTTPException(409, "Thiếu chứng từ cước của kiện cần hoàn")
        credit = Decimal(so.subtotal) + Decimal(so.delivery.delivery_fee)
        tx = refund_to_wallet(db, order.customer_id, payment.amount, order.id, "Hoàn tiền kiện đã hủy",
                              parcel_id=so.id, parcel_amount=credit)
        if tx:
            refunded = total_refunded(db, tx.wallet_id, order.id)
            payment.status = "REFUNDED" if refunded == payment.amount else "PARTIALLY_REFUNDED"
            order.payment_status = payment.status
    so.status = "CANCELLED"
    if so.delivery:
        so.delivery.status = "CANCELLED"
        if so.delivery.job and so.delivery.job.status not in {"DELIVERED", "CANCELLED", "FAILED", "EXPIRED"}:
            if so.delivery.job.driver:
                other_active = db.scalar(
                    select(DeliveryJob.id).where(
                        DeliveryJob.driver_id == so.delivery.job.driver_id,
                        DeliveryJob.id != so.delivery.job.id,
                        DeliveryJob.status.not_in(["DELIVERED", "CANCELLED", "FAILED", "EXPIRED"]),
                    ).limit(1)
                )
                if not other_active:
                    so.delivery.job.driver.status = "AVAILABLE"
            record_transition(db, so.delivery.job, "CANCELLED", actor_id, event_type=event_type,
                              metadata={"reason": reason} if reason else None)
        elif (refund_already_recorded and event_type == "ADMIN_PREPAID_CANCELLED"
              and dispatch_cutoff.stopped_event(so.delivery.job)):
            job = so.delivery.job
            db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
                                 event_type=event_type, actor_user_id=actor_id,
                                 from_status=job.status, to_status=job.status, metadata_json={"reason": reason}))

    delivery_date = getattr(so.order, "requested_delivery_date", None)
    for item in (so.order.items if so.order else []):
        if item.shop_id == so.shop_id:
            release_item_reservation(db, item, delivery_date)

    db.flush()
    all_statuses = [x.status for x in db.scalars(select(SellerOrder).where(SellerOrder.order_id == so.order_id)).all()]
    agg = aggregate_order_status(all_statuses)
    if agg:
        order.status = agg
    if agg == "CANCELLED" and payment and payment.status in {"PENDING", "UNPAID"}:
        payment.status = order.payment_status = "CANCELLED"
    elif payment and payment.method == "COD" and payment.status == "PARTIALLY_PAID":
        gross = sum(cod.confirmed_collections(db, order.id).values(), Decimal("0"))
        payable = cod.payable_amount(order)
        if gross > payable:
            raise HTTPException(409, "Cần đối soát khoản COD đã thu trước khi hủy")
        cod.update_payment(order, gross, payable)
    if agg == "CANCELLED":
        _release_cancelled_voucher(db, order)
    commercial_loyalty.sync_order_award(db, order)

@router.get("/admin/grab-bookings/pending")
def admin_pending_grab_bookings(after_id: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    rows = db.execute(select(Delivery.seller_order_id, Delivery.id, Delivery.status).where(
        Delivery.provider == "GRABEXPRESS", Delivery.provider_delivery_id.is_(None),
        Delivery.seller_order_id > after_id,
    ).order_by(Delivery.seller_order_id).limit(101)).all()
    items = [{"seller_order_id": parcel_id, "delivery_id": delivery_id, "delivery_status": status,
              "merchant_reference": f"seller-order-{parcel_id}"}
             for parcel_id, delivery_id, status in rows[:100]]
    return {"items": items, "next_after_id": items[-1]["seller_order_id"] if len(rows) > 100 else None}


@router.post("/seller/orders/{seller_order_id}/delivery", include_in_schema=False)
def request_seller_delivery(seller_order_id: int, user: User = Depends(current_user)):
    if user.role != "SELLER":
        raise HTTPException(403, "Seller role required")
    raise HTTPException(410, "EXTERNAL_BOOKING_RETIRED")


# Compatibility ingress for pre-cutover Grab deliveries, never a booking creator.
@router.post("/webhooks/grabexpress")
async def grabexpress_webhook(request: Request, db: Session = Depends(get_db)):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 65536:
            raise HTTPException(413, "Provider callback exceeds 64 KiB")
        body.extend(chunk)
    signature = request.headers.get("Grab-Webhook-Signature") or request.headers.get("X-Grab-Signature")
    if not signature or not signature.isascii() or not verify_grab_signature(body, signature):
        raise HTTPException(401, "Invalid GrabExpress signature")
    try:
        payload = json.loads(body)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid JSON payload")
    if not isinstance(payload, dict):
        raise HTTPException(400, "Expected a JSON object")
    fields = grab_webhook_fields(payload)
    provider_id = fields["provider_delivery_id"]
    if type(provider_id) not in (str, int) or not 0 < len(str(provider_id)) <= 120 or not str(provider_id).strip():
        raise HTTPException(400, "Missing provider delivery id")
    event_id = fields["event_id"]
    if event_id is not None:
        if type(event_id) not in (str, int) or not 0 < len(str(event_id)) <= 160 or not str(event_id).strip():
            raise HTTPException(400, "Invalid provider event id")
        event_id = str(event_id)
    provider_id = str(provider_id)
    status = fields["status"]
    if not isinstance(status, str) or len(status) > 40 or any(fields[k] is not None and (not isinstance(fields[k], str) or len(fields[k]) > limit)
                              for k, limit in (("driver_name", 120), ("driver_phone", 30), ("tracking_url", 1000))):
        raise HTTPException(400, "Invalid provider callback fields")
    status = status.upper()
    if len(status) > 40:
        raise HTTPException(400, "Invalid provider callback status")
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    event_key = "id:" + event_id if event_id is not None else "body:" + digest
    _acquire_sqlite_write_lock(db, "Another delivery update is in progress")
    booking = (Delivery.provider == "GRABEXPRESS", Delivery.provider_delivery_id == str(provider_id))
    parent_id = select(SellerOrder.order_id).join(Delivery).where(*booking).scalar_subquery()
    order = db.scalar(select(Order).where(Order.id == parent_id).with_for_update())
    parcel_id = select(Delivery.seller_order_id).where(*booking).scalar_subquery()
    parcel = db.scalar(select(SellerOrder).where(SellerOrder.id == parcel_id, SellerOrder.order_id == order.id).with_for_update()) if order else None
    delivery = db.scalar(select(Delivery).where(*booking, Delivery.seller_order_id == parcel.id).with_for_update()) if parcel else None
    delivery_id = delivery.id if delivery else None
    event = grab_webhook_log.claim(db, event_key, provider_id, delivery_id, digest)

    def record(disposition, *, update=True):
        grab_webhook_log.record(db, event, provider_id, delivery_id, digest, status, disposition, update=update)

    if (event.disposition == "LEGACY_CONFLICT" or event.booking_id != provider_id or
            (event.delivery_id is not None and event.delivery_id != delivery_id)):
        record("BOOKING_CONFLICT", update=False)
        raise HTTPException(409, "Provider event belongs to a different delivery")
    if event.payload_digest is not None and event.payload_digest != digest:
        record("PAYLOAD_CONFLICT", update=False)
        raise HTTPException(409, "Provider event content differs from the original")
    if not delivery:
        record("UNKNOWN_BOOKING")
        raise HTTPException(404, "Delivery not found")
    review_id = db.scalar(select(DeliveryEvent.id).where(
        DeliveryEvent.delivery_id == delivery.id, DeliveryEvent.event_type == "PROVIDER_CANCEL_REVIEW"
    ).limit(1))
    review_pending = review_id or grab_webhook_log.cancellation_on_hold(db, delivery.id)
    if event.disposition == "LEGACY":
        old_review = db.get(DeliveryEvent, review_id) if review_id else None
        if not (old_review and status == "CANCELLED" and str((old_review.metadata_json or {}).get("event_id")) == event_id
                and delivery.status != "CANCELLED"):
            record("LEGACY_UNVERIFIED", update=False)
            return {"message": "reconciliation_required", "status": delivery.status}
        event.payload_digest = digest
    retry_cancellation = event.disposition == "CANCEL_RECONCILIATION" and delivery.status != "CANCELLED"
    if event.disposition not in {"NEW", "UNKNOWN_BOOKING", "LEGACY"} and not retry_cancellation:
        record("DUPLICATE", update=False)
        if event.disposition in {"RECONCILIATION", "MANUAL_CONFLICT"}:
            return {"message": "reconciliation_required", "status": delivery.status}
        return {"message": "duplicate"}
    status_map = {
        "ASSIGNED": "DRIVER_ASSIGNED", "DRIVER_ASSIGNED": "DRIVER_ASSIGNED",
        "PICKED_UP": "PICKED_UP", "IN_TRANSIT": "DELIVERING", "DELIVERING": "DELIVERING",
        "COMPLETED": "DELIVERED", "DELIVERED": "DELIVERED", "CANCELLED": "CANCELLED",
    }
    mapped = status_map.get(status)
    if not mapped:
        record("UNKNOWN_STATUS")
        return {"message": "ignored", "status": delivery.status}
    if delivery.status in {"DELIVERED", "CANCELLED", "FAILED", "RETURN_PENDING"}:
        record("TERMINAL")
        return {"message": "ignored", "status": delivery.status}
    rank = {"DRIVER_ASSIGNED": 1, "PICKED_UP": 2, "DELIVERING": 3, "DELIVERED": 4}
    if mapped in rank and rank.get(delivery.status, 0) > rank[mapped]:
        record("STALE")
        return {"message": "ignored", "status": delivery.status}
    if review_pending and mapped != "CANCELLED":
        record("RECONCILIATION")
        return {"message": "reconciliation_required", "status": delivery.status}
    if mapped == delivery.status and not any(fields[k] and fields[k] != getattr(delivery, k)
                                              for k in ("driver_name", "driver_phone", "tracking_url")):
        record("UNCHANGED")
        return {"message": "ignored", "status": delivery.status}
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id).with_for_update())
    if job and job.driver_id is not None:
        # An independently assigned local driver is another source of parcel and cash evidence.
        record("MANUAL_CONFLICT")
        return {"message": "reconciliation_required", "status": delivery.status}
    message = "processed"
    if mapped == "CANCELLED":
        try:
            # A late stock/ledger guard can fail after earlier updates. Keep all
            # those updates inside the savepoint and preserve the provider notice.
            with db.begin_nested():
                _cancel_parcel(db, order, parcel, None, "PROVIDER_CANCELLED")
        except (HTTPException, DriverWorkflowError, InventoryReservationError) as error:
            if isinstance(error, HTTPException) and error.status_code != 409:
                raise
            if job and not review_id:
                db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                     event_type="PROVIDER_CANCEL_REVIEW", from_status=job.status, to_status=job.status,
                                     metadata_json={"provider_status": "CANCELLED", "event_id": event_id,
                                                    "reason": getattr(error, "code", None) or getattr(error, "detail", None)}))
            message = "reconciliation_required"
    elif mapped:
        delivery.status = mapped
        if mapped in {"PICKED_UP", "DELIVERING"}:
            parcel.status = "DELIVERING"
        elif mapped == "DELIVERED":
            parcel.status = "DELIVERED"
        db.flush()
        statuses = db.scalars(select(SellerOrder.status).where(SellerOrder.order_id == order.id)).all()
        aggregate = aggregate_order_status(statuses)
        if order and aggregate:
            order.status = aggregate
    if event_id and message == "processed":
        delivery.last_webhook_id = event_id
    for key in ("driver_name", "driver_phone", "tracking_url"):
        if message == "processed" and fields.get(key):
            setattr(delivery, key, fields[key])
    record("APPLIED" if message == "processed" else "CANCEL_RECONCILIATION")
    if delivery.job and (message == "processed" or not review_pending):
        _publish_delivery_update(delivery.job)
    return {"message": message, "status": delivery.status}
