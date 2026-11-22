import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from pathlib import Path
from app.schema_upgrade import verify_schema_ready
from app.api.routes import router
from app.api.review_images import router as review_images_router
from app.database import SessionLocal
from app.database import engine
from app.config import settings
from app.services.driver_service import process_live_dispatch, reassign_timed_out_jobs
from app.services.road_distance_service import MotorcycleRouteProvider
from app.services.location_retention_service import cleanup_expired_locations
from app.services.inventory_service import InventoryReservationError
from app.services.vietmap_road_distance import configured_road_provider

logger = logging.getLogger(__name__)

def _expire_driver_offers():
    if settings.recovery_mode:
        return
    db = SessionLocal()
    try:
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
    if settings.recovery_mode:
        return
    db = SessionLocal()
    try:
        count = cleanup_expired_locations(db)
        db.commit()
        if count:
            logger.info("Removed %s expired inactive-driver location sample(s)", count)
    except Exception:
        db.rollback()
        logger.exception("Driver location retention pass failed")
    finally:
        db.close()

async def _driver_offer_worker():
    next_cleanup = asyncio.get_running_loop().time()
    while True:
        await asyncio.to_thread(_expire_driver_offers)
        if asyncio.get_running_loop().time() >= next_cleanup:
            await asyncio.to_thread(_cleanup_location_history)
            next_cleanup = asyncio.get_running_loop().time() + max(60, settings.location_retention_cleanup_interval_seconds)
        await asyncio.sleep(15)

@asynccontextmanager
async def lifespan(app):
    if os.environ.get("APP_ENV", "").strip().lower() == "integration-test":
        integration_support = str(Path(__file__).resolve().parents[1] / "tests" / "integration")
        if integration_support not in sys.path:
            sys.path.insert(0, integration_support)
        from safety import install_write_guard, verify_target

        verify_target()
        install_write_guard(engine)
    if "sqlite" not in settings.database_url:
        verify_schema_ready()
    configured_road_provider(settings)
    worker = None if settings.recovery_mode else asyncio.create_task(_driver_offer_worker())
    try:
        yield
    finally:
        if worker is not None:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

api_app=FastAPI(title="AI Flower Marketplace API",version="3.5.0",lifespan=lifespan)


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
    if request.url.path in {"/api/v1/auth/verify-email", "/api/v1/auth/reset-password"}:
        details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})
    return await request_validation_exception_handler(request, error)

MEDIA_DIR = settings.media_root.resolve()
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
def _is_private_delivery_media(path: str) -> bool:
    return path.replace("\\", "/").split("/", 1)[0].casefold() == "delivery_photos"


class PublicMediaFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        # Delivery evidence is private and is served only by authorized API routes.
        if _is_private_delivery_media(path):
            return Response(status_code=404)
        return await super().get_response(path, scope)

api_app.mount("/media", PublicMediaFiles(directory=MEDIA_DIR), name="media")
def cors_allowed_origins(app_env: str, configured: list[str] | None = None) -> list[str]:
    if app_env.strip().casefold() in {"production", "prod"}:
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
@api_app.get("/")
def root(): return {"name":"AI Flower Marketplace API","version":"3.5.0","docs":"/docs"}
@api_app.get("/health")
def health(): return {"status":"ok","version":"3.5.0"}

@api_app.get("/ready")
def ready():
    headers = {"Cache-Control": "no-store"}
    if settings.recovery_mode:
        headers["Retry-After"] = "60"
        return JSONResponse(status_code=503, content={"status": "recovery"}, headers=headers)
    try:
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
)
app = api_app
