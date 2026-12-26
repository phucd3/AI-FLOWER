import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager, ExitStack
from urllib.parse import urlsplit
from fastapi import FastAPI, HTTPException
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from pathlib import Path
from app.schema_upgrade import verify_schema_ready
from app.config import settings
from app.production_policy import ProductionWritePolicy, operational_guard, capability_projection
from app import commercial_runtime, self_hosted_runtime

if settings.commercial_railway_reuse_staging or settings.self_hosted:
    # Routes initialize media directories at import time.
    commercial_runtime.verify_deployment(settings)

from app.api.onboarding import purge_registrations, router as onboarding_router
from app.api.catalog_admin import router as catalog_admin_router
from app.api.address_search import router as address_search_router
from app.api.admin_accounts import router as admin_accounts_router
from app.api.inventory_calendar import router as inventory_calendar_router
from app.api.external_shipping import router as external_shipping_router
from app.api.external_claims import router as external_claims_router
from app.api.commercial_mis import router as commercial_mis_router
from app.api.inventory_costing import router as inventory_costing_router
from app.api.routes import _publish_delivery_update, router
from app.schemas import VoucherCreateIn
from app.api.review_images import router as review_images_router
from app.api.seller_finance import router as seller_finance_router
from app.api.social_auth import router as social_auth_router
from app.database import SessionLocal
from app.database import engine
from app.demo_read_only import DemoReadOnlyMiddleware
from app.upload_limits import CommercialUploadLimit
from app.academic_limits import (
    READ_METHODS, WEBHOOKS, client_network, limit_request, proxy_authenticated, purge_rate_buckets,
    storefront_origin_matches,
)
from starlette.concurrency import run_in_threadpool
from app.services.driver_service import process_live_dispatch, reassign_timed_out_jobs
from app.services.dispatch_cutoff import stop_due_jobs
from app.services.road_distance_service import MotorcycleRouteProvider
from app.services.location_retention_service import cleanup_expired_locations
from app.services.inventory_service import InventoryReservationError
from app.services.vietmap_road_distance import configured_road_provider

logger = logging.getLogger(__name__)


class OAuthAccessLogFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, status = record.args
            if isinstance(path, str) and path.startswith('/api/v1/auth/social/') and '/callback?' in path:
                record.args = (client, method, path.split('?', 1)[0], version, status)
        return True


logging.getLogger('uvicorn.access').addFilter(OAuthAccessLogFilter())

def _expire_driver_offers():
    if settings.recovery_mode or settings.demo_read_only or operational_guard():
        return
    db = SessionLocal()
    try:
        try:
            stop_due_jobs(db, _publish_delivery_update)
        except Exception:
            db.rollback()
            logger.exception("No-driver cutoff pass failed")
        provider = configured_road_provider(settings)
        count = reassign_timed_out_jobs(db, provider)
        db.commit()
        if isinstance(provider, MotorcycleRouteProvider):
            count += int(process_live_dispatch(db, provider) is not None)
        if count:
            logger.info("Reassigned %s expired driver offer(s)", count)
    except Exception:
        db.rollback()
        logger.exception("Driver-offer reassignment pass failed")
    finally:
        db.close()

def _cleanup_location_history():
    if settings.recovery_mode or settings.demo_read_only or operational_guard():
        return
    db = SessionLocal()
    try:
        count = cleanup_expired_locations(db)
        if settings.protected_storefront:
            purge_rate_buckets(db)
            if settings.onboarding_available:
                purge_registrations(db)
        db.commit()
        if count:
            logger.info("Removed %s expired inactive-driver location sample(s)", count)
    except Exception:
        db.rollback()
        logger.exception("Driver location retention pass failed")
    finally:
        db.close()

async def _driver_offer_worker(stop=None):
    next_cleanup = asyncio.get_running_loop().time()
    while stop is None or not stop.is_set():
        await asyncio.to_thread(_expire_driver_offers)
        if asyncio.get_running_loop().time() >= next_cleanup:
            await asyncio.to_thread(_cleanup_location_history)
            next_cleanup = asyncio.get_running_loop().time() + max(60, settings.location_retention_cleanup_interval_seconds)
        if stop is None:
            await asyncio.sleep(15)
        else:
            try:
                await asyncio.wait_for(stop.wait(), timeout=15)
            except TimeoutError:
                pass


async def _watch_self_hosted_writer(pid):
    while True:
        await asyncio.sleep(3)
        try:
            if await asyncio.wait_for(asyncio.to_thread(self_hosted_runtime.writer_lock_held, engine, pid), timeout=5):
                continue
        except (SQLAlchemyError, TimeoutError):
            pass
        logger.critical("SELF_HOSTED writer lock lost. Stopping the process.")
        os._exit(1)

@asynccontextmanager
async def lifespan(app):
    local_system_id = None
    if os.environ.get("APP_ENV", "").strip().lower() == "integration-test":
        integration_support = str(Path(__file__).resolve().parents[1] / "tests" / "integration")
        if integration_support not in sys.path:
            sys.path.insert(0, integration_support)
        from safety import install_write_guard, verify_target

        verify_target()
        install_write_guard(engine)
    if settings.commercial_live:
        reuse = settings.commercial_railway_reuse_staging
        local_system_id = commercial_runtime.verify_deployment(settings)
        commercial_runtime.verify_database(engine, reuse_staging=reuse)
    if "sqlite" not in settings.database_url:
        verify_schema_ready()
    if settings.commercial_live:
        commercial_runtime.verify_ledger(engine)
        commercial_runtime.verify_provenance(engine, settings.commercial_data_mode)
        commercial_runtime.verify_order_provenance(engine)
        if settings.commercial_checkout_enabled or settings.commercial_cod_checkout_enabled:
            from app.services.minimum_order_payable import verify_schema_ready as verify_minimum_payable_schema
            verify_minimum_payable_schema(engine)
        if settings.commercial_seller_pickup_confirmation_enabled:
            from app.services.seller_pickup import verify_schema_ready as verify_seller_pickup_schema
            verify_seller_pickup_schema(engine)
        if settings.payos_limited_live_pilot_enabled:
            from app.services.limited_payos import verify_schema_ready as verify_limited_payos_schema
            verify_limited_payos_schema(engine)
    if settings.academic_demo:
        from app.railway_academic import verify_runtime
        verify_runtime(engine)
    configured_road_provider(settings)
    with ExitStack() as runtime:
        watch = None
        if local_system_id:
            pid = runtime.enter_context(self_hosted_runtime.hold_writer_lock(engine, settings.media_root, local_system_id))
            app.state.writer_pid = pid
            watch = asyncio.create_task(_watch_self_hosted_writer(pid))
        stop = asyncio.Event()
        worker = (None if settings.recovery_mode or settings.demo_read_only or operational_guard()
                  else asyncio.create_task(_driver_offer_worker(stop)))
        try:
            yield
        finally:
            stop.set()
            if worker is not None:
                if local_system_id:
                    await worker
                else:
                    worker.cancel()
                    try:
                        await worker
                    except asyncio.CancelledError:
                        pass
            if watch is not None:
                watch.cancel()
                try:
                    await watch
                except asyncio.CancelledError:
                    pass
                app.state.writer_pid = None

api_app=FastAPI(
    title="AI FLOWER Marketplace API", version="3.5.0", lifespan=lifespan,
    openapi_url=None if settings.protected_storefront else "/openapi.json",
)

api_app.add_middleware(CommercialUploadLimit)
api_app.add_middleware(DemoReadOnlyMiddleware)
api_app.add_middleware(ProductionWritePolicy)

@api_app.middleware("http")
async def enforce_storefront_ingress(request, call_next):
    if not settings.protected_storefront or not request.url.path.startswith(("/api/", "/media/")):
        return await call_next(request)
    try:
        if not proxy_authenticated(request.headers):
            raise HTTPException(403, "Storefront ingress required" if settings.commercial_live else "Academic ingress required")
        path = request.url.path.rstrip("/")
        if settings.commercial_live and path == "/api/v1/webhooks/grabexpress":
            raise HTTPException(404, "Webhook unavailable")
        if (request.method not in READ_METHODS and path not in WEBHOOKS
                and not storefront_origin_matches(request)):
            raise HTTPException(403, "Invalid request origin")
        if request.method != "OPTIONS":
            await run_in_threadpool(limit_request, request, client_network(request.headers))
    except HTTPException as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    if settings.commercial_live and request.headers.getlist("x-forwarded-proto") == ["https"]:
        # Caddy sets this header and authenticates above. Keep Starlette's
        # canonical-path redirects on the same HTTPS storefront origin.
        request.scope["scheme"] = "https"
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@api_app.middleware("http")
async def block_writes_during_recovery(request, call_next):
    if settings.recovery_mode:
        path = request.url.path
        inspect_only = request.method in {"GET", "HEAD"} and (
            path in {"/health", "/ready"} or path.startswith("/media/")
            or (path.startswith("/api/v1/delivery-photos/") and path.endswith("/content"))
        )
        if not inspect_only:
            return JSONResponse({"detail": "RECOVERY_IN_PROGRESS"}, status_code=503, headers={"Retry-After": "60"})
    return await call_next(request)

@api_app.exception_handler(InventoryReservationError)
async def inventory_conflict(_request, error: InventoryReservationError):
    return JSONResponse(status_code=409, content={"detail": {"code": error.code, "message": error.message}})


@api_app.exception_handler(RequestValidationError)
async def validation_error(request, error: RequestValidationError):
    if request.url.path.rstrip('/') == '/api/v1/catalog/image-search':
        return JSONResponse(status_code=422, content={'detail': 'Dữ liệu tìm ảnh không hợp lệ.'})
    if request.url.path.startswith('/api/v1/auth/social/'):
        return JSONResponse(status_code=422, content={'detail': 'Yêu cầu đăng nhập không hợp lệ'})
    if request.url.path.startswith(("/api/v1/seller/finance", "/api/v1/admin/finance")):
        return JSONResponse(status_code=422, content={"detail": "Thông tin tài chính không hợp lệ"})
    if request.url.path.rstrip("/") == "/api/v1/vouchers" and request.method == "POST":
        # Field locations and stable error types are enough to guide the form.
        details = []
        for item in error.errors():
            loc = item["loc"]
            if len(loc) >= 2 and loc[1] in VoucherCreateIn.model_fields:
                details.append({"loc": loc[:2], "type": item["type"]})
            else:
                details.append({"loc": ["body"], "type": item["type"]})
        return JSONResponse(status_code=422, content={"detail": details})
    if request.url.path.rstrip('/') in {"/api/v1/auth/register", "/api/v1/auth/verify-email",
                                        "/api/v1/auth/resend-verification", "/api/v1/auth/login",
                                        "/api/v1/auth/reset-password", "/api/v1/auth/forgot-password"} or (
        settings.commercial_live and request.url.path.rstrip("/") == "/api/v1/auth/change-password"
    ):
        details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})
    if settings.commercial_live:
        # Pydantic includes rejected input and context by default. Return only
        # a fixed diagnostic for Commercial requests outside the auth UX above.
        return JSONResponse(status_code=422, content={"detail": "Dữ liệu gửi lên không hợp lệ"})
    return await request_validation_exception_handler(request, error)

MEDIA_DIR = settings.media_root.resolve()
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
def _is_private_delivery_media(path: str) -> bool:
    return path.replace("\\", "/").split("/", 1)[0].casefold() == "delivery_photos"


class PublicMediaFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        # Delivery evidence is private and is served only by authorized API routes.
        if _is_private_delivery_media(path) or path == self_hosted_runtime.MEDIA_MARKER:
            return Response(status_code=404)
        return await super().get_response(path, scope)

api_app.mount("/media", PublicMediaFiles(directory=MEDIA_DIR), name="media")
def cors_allowed_origins(app_env: str, configured: list[str] | None = None) -> list[str]:
    if app_env.strip().casefold() in {"production", "prod", "academic_demo", "commercial_live"}:
        return list(configured or [])
    origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
    if app_env.strip().lower() == "demo":
        # The isolated demo is opened at this exact origin. Keep localhost:5174
        # out of the policy so browser origin matching stays explicit.
        origins.append("http://127.0.0.1:5174")
    return origins


allowed_origins = cors_allowed_origins(settings.app_env, settings.frontend_origins)
api_app.include_router(router,prefix="/api/v1")
api_app.include_router(review_images_router, prefix="/api/v1")
api_app.include_router(seller_finance_router, prefix="/api/v1")
if settings.financial_ledger_w03_test_enabled:
    from app.api.financial_w03 import router as financial_w03_router

    api_app.include_router(financial_w03_router, prefix="/api/v1")
if settings.finance_ui_w04_test_enabled:
    from app.api.financial_w04 import router as financial_w04_router

    api_app.include_router(financial_w04_router, prefix="/api/v1")
if settings.finance_closure_w041_test_enabled:
    from app.api.financial_closure_w041 import router as financial_closure_w041_router

    api_app.include_router(financial_closure_w041_router, prefix="/api/v1")
api_app.include_router(social_auth_router, prefix="/api/v1")
api_app.include_router(onboarding_router, prefix="/api/v1")
if settings.commercial_live:
    api_app.include_router(commercial_mis_router, prefix="/api/v1")
    api_app.include_router(inventory_costing_router, prefix="/api/v1")
    api_app.include_router(catalog_admin_router, prefix="/api/v1")
    api_app.include_router(address_search_router, prefix="/api/v1")
if settings.commercial_live and settings.commercial_data_mode=='TEST':
    api_app.include_router(external_shipping_router, prefix="/api/v1")
    api_app.include_router(external_claims_router, prefix="/api/v1")
    if settings.marketplace_community_enabled:
        from app.api.marketplace_community import router as marketplace_community_router
        api_app.include_router(marketplace_community_router, prefix="/api/v1")
if not settings.academic_demo:
    api_app.include_router(admin_accounts_router, prefix="/api/v1")
    api_app.include_router(inventory_calendar_router, prefix="/api/v1")
@api_app.get("/")
def root():
    result = {"name": "AI FLOWER Marketplace API", "version": "3.5.0"}
    if not settings.protected_storefront:
        result["docs"] = "/docs"
    return result
@api_app.get("/health")
def health(): return {"status":"ok","version":"3.5.0"}

@api_app.get("/api/v1/storefront-mode")
def storefront_mode():
    result = {"demo_read_only": settings.demo_read_only}
    if settings.self_hosted_academic:
        result["academic_test"] = True
    if settings.mixed_checkout_available:
        result["mixed_checkout_enabled"] = True
        if settings.shipping_voucher_hold_enabled and not settings.financial_ledger_w03_test_enabled:
            result['shipping_voucher_checkout_enabled'] = True
            from app.services import local_goods_vouchers, local_shipping_vouchers

            with SessionLocal() as db:
                if local_goods_vouchers.available(db):
                    result['local_shipping_voucher_checkout_enabled'] = True
                    if local_shipping_vouchers.prepaid_available(db):
                        result['local_shipping_payos_vouchers_enabled'] = True
    if settings.marketplace_community_enabled and not settings.demo_read_only:
        result["community_enabled"] = bool(settings.marketplace_community_enabled and settings.commercial_live
            and settings.commercial_data_mode == "TEST" and not settings.commercial_operational_guard_enabled
            and not settings.recovery_mode)
    if operational_guard():
        result['operations'] = capability_projection()
        if settings.academic_seller_voucher_writes_available:
            from app.services import commercial_vouchers

            with SessionLocal() as db:
                result['operations']['academic_seller_voucher_writes'] = commercial_vouchers.academic_write_ready(db)
    return result

@api_app.get("/ready")
def ready():
    headers = {"Cache-Control": "no-store"}
    if settings.recovery_mode:
        headers["Retry-After"] = "60"
        return JSONResponse(status_code=503, content={"status": "recovery"}, headers=headers)
    try:
        if settings.self_hosted:
            if not self_hosted_runtime.writer_lock_held(engine, getattr(api_app.state, "writer_pid", None)):
                return JSONResponse(status_code=503, content={"status": "unavailable"}, headers=headers)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "unavailable"}, headers=headers)
    return JSONResponse(content={"status": "ready"}, headers=headers)


# Wrap FastAPI's completed middleware stack so CORS also covers responses from
# its outer server-error handler, while keeping the exported app a FastAPI
# instance for lifespan-aware test clients and ASGI tooling.
api_app.middleware_stack = CORSMiddleware(
    api_app.build_middleware_stack(),
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)
if settings.protected_storefront:
    api_app.middleware_stack = TrustedHostMiddleware(
        api_app.middleware_stack,
        allowed_hosts=[
            *(urlsplit(origin).hostname for origin in allowed_origins),
            ("healthcheck.aiflower.internal" if settings.self_hosted
             else "healthcheck.railway.app"),
        ],
        www_redirect=False,
    )
app = api_app
