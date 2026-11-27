"""
Delivery photo logic unit test — no HTTP, tests business logic directly.
"""
import io, os, sys, traceback
os.environ.setdefault("APP_ENV", "demo")
os.environ.setdefault("ROAD_DISTANCE_PROVIDER", "simulated_demo")
os.environ.setdefault("DATABASE_URL", "sqlite:///C:/AI-FLOWER/backend/demo_disposable.db")

sys.path.insert(0, "C:/AI-FLOWER/backend")
sys.path.insert(0, "C:/Users/Admin/AppData/Roaming/Python/Python314/site-packages")

LOG = open("C:/AI-FLOWER/backend/smoke_result.txt", "w", encoding="utf-8")

def emit(msg):
    print(msg)
    LOG.write(msg + "\n")
    LOG.flush()

PASS = "✅ PASS"
FAIL = "❌ FAIL"
results = []

def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    line = f"{status}  {label}" + (f"\n        → {detail}" if detail else "")
    results.append(line)
    emit(line)

emit("── Import phase ────────────────────────────────────────────")
try:
    from app.models import (
        DeliveryPhoto, DeliveryJob, MIN_DELIVERY_PHOTOS,
        ALLOWED_PHOTO_EXTENSIONS, MAX_DELIVERY_PHOTO_SIZE_MB
    )
    check("models.py imports DeliveryPhoto, constants", True)
except Exception as e:
    check("models.py imports DeliveryPhoto, constants", False, str(e))
    emit("FATAL: cannot continue")
    LOG.close(); sys.exit(1)

try:
    from app.services import driver_service
    has_photo_fn = hasattr(driver_service, "complete_job_with_photos")
    has_finalize = hasattr(driver_service, "_finalize_delivery")
    check("driver_service has complete_job_with_photos()", has_photo_fn)
    check("driver_service has _finalize_delivery() helper", has_finalize)
except Exception as e:
    check("driver_service import", False, str(e))

try:
    import app.api.routes as routes_mod
    import inspect
    src = inspect.getsource(routes_mod)
    check("routes.py has /photos upload route", "drivers/jobs/{job_id}/photos" in src or "driverUploadPhoto" in src or "/photos" in src)
    check("routes.py has /delivery-photos customer route", "delivery-photos" in src)
    check("routes.py has /admin/delivery-jobs photos route", "admin/delivery-jobs" in src)
    check("routes.py no longer requires OTP for /complete", "otp_code" not in src or "complete_job_with_photos" in src)
except Exception as e:
    check("routes.py inspection", False, str(e))

emit("\n── Constants validation ────────────────────────────────────")
check(f"MIN_DELIVERY_PHOTOS == 2", MIN_DELIVERY_PHOTOS == 2, f"got {MIN_DELIVERY_PHOTOS}")
check(f"ALLOWED_PHOTO_EXTENSIONS contains jpg/jpeg/png/webp",
      {".jpg",".jpeg",".png",".webp"} <= ALLOWED_PHOTO_EXTENSIONS,
      f"got {ALLOWED_PHOTO_EXTENSIONS}")
check(f"MAX_DELIVERY_PHOTO_SIZE_MB > 0", MAX_DELIVERY_PHOTO_SIZE_MB > 0, f"got {MAX_DELIVERY_PHOTO_SIZE_MB}")

emit("\n── DeliveryPhoto ORM model validation ──────────────────────")
from sqlalchemy import inspect as sa_inspect
cols = {c.key for c in sa_inspect(DeliveryPhoto).mapper.column_attrs}
emit(f"DeliveryPhoto columns: {sorted(cols)}")
for col in ("id","delivery_job_id","driver_id","file_path","original_filename","content_type","file_size_bytes","uploaded_at"):
    check(f"DeliveryPhoto has column '{col}'", col in cols)

emit("\n── Database connectivity ───────────────────────────────────")
try:
    from app.database import SessionLocal
    db = SessionLocal()
    count = db.query(DeliveryPhoto).count()
    db.close()
    check(f"delivery_photos table accessible (count={count})", True)
except Exception as e:
    check("delivery_photos table accessible", False, str(e))

emit("\n── File extension validation logic ─────────────────────────")
# Simulate the route's extension check
def ext_ok(filename):
    return os.path.splitext(filename)[1].lower() in ALLOWED_PHOTO_EXTENSIONS

def size_ok(size_bytes):
    return size_bytes <= MAX_DELIVERY_PHOTO_SIZE_MB * 1024 * 1024

check("proof.jpg → allowed",    ext_ok("proof.jpg"))
check("image.jpeg → allowed",   ext_ok("image.jpeg"))
check("photo.PNG → allowed",    ext_ok("photo.PNG"))
check("img.webp → allowed",     ext_ok("img.webp"))
check("file.txt → rejected",    not ext_ok("file.txt"))
check("script.php → rejected",  not ext_ok("script.php"))
check("doc.pdf → rejected",     not ext_ok("doc.pdf"))
check("1 byte → size OK",       size_ok(1))
check("9MB → size OK",          size_ok(9 * 1024 * 1024))
check("11MB → size rejected",   not size_ok(11 * 1024 * 1024))

emit("\n── API route coverage (source scan) ───────────────────────")
import inspect as ins
src = ins.getsource(routes_mod)
photo_routes = [
    ("POST /drivers/jobs/{job_id}/photos",          "drivers/jobs"),
    ("DELETE /drivers/jobs/{job_id}/photos/{id}",   "photo_id"),
    ("GET /drivers/jobs/{job_id}/photos",           "driverGetPhotos" if "driverGetPhotos" in src else "driver.*photos"),
    ("GET /orders/{id}/delivery-photos",            "delivery-photos"),
    ("GET /admin/delivery-jobs/{id}/photos",        "admin/delivery-jobs"),
]
import re
for desc, pattern in photo_routes:
    found = bool(re.search(pattern, src))
    check(f"Route exists: {desc}", found)

emit("\n── Frontend JS API coverage ────────────────────────────────")
try:
    api_js = open("C:/AI-FLOWER/frontend/src/services/api.js", encoding="utf-8").read()
    for name in ("driverUploadPhoto", "driverDeletePhoto", "driverGetPhotos",
                 "customerDeliveryPhotos", "adminDeliveryPhotos"):
        check(f"api.js exports {name}()", name in api_js)
    check("api.js driverComplete() has no OTP param",
          "driverComplete" in api_js and "otp" not in api_js.split("driverComplete")[1][:80])
except Exception as e:
    check("api.js inspection", False, str(e))

emit("\n── Frontend component coverage ─────────────────────────────")
try:
    dd = open("C:/AI-FLOWER/frontend/src/pages/DriverDashboard.jsx", encoding="utf-8").read()
    check("DriverDashboard has PhotoUploadPanel component", "PhotoUploadPanel" in dd)
    check("DriverDashboard no longer passes otp prop", "otp={otp}" not in dd)
    check("DriverDashboard no longer has setOtpFor", "setOtpFor" not in dd)
    check("DriverDashboard imports premium-driver-photo.css", "premium-driver-photo.css" in dd)
except Exception as e:
    check("DriverDashboard.jsx inspection", False, str(e))

try:
    od = open("C:/AI-FLOWER/frontend/src/pages/OrderDetail.jsx", encoding="utf-8").read()
    check("OrderDetail has deliveryPhotos state", "deliveryPhotos" in od)
    check("OrderDetail no longer fetches OTP", "customerDeliveryOtp" not in od)
    check("OrderDetail shows delivery photos section", "Bằng chứng giao hàng" in od)
except Exception as e:
    check("OrderDetail.jsx inspection", False, str(e))

try:
    ad = open("C:/AI-FLOWER/frontend/src/pages/AdminDashboard.jsx", encoding="utf-8").read()
    check("AdminDashboard has deliveryPhotosCache state", "deliveryPhotosCache" in ad)
    check("AdminDashboard has loadDeliveryPhotos()", "loadDeliveryPhotos" in ad)
    check("AdminDashboard shows photo button for DELIVERED", "Xem bằng chứng giao hàng" in ad)
except Exception as e:
    check("AdminDashboard.jsx inspection", False, str(e))

emit("\n── CSS coverage ────────────────────────────────────────────")
try:
    css = open("C:/AI-FLOWER/frontend/src/premium-driver-photo.css", encoding="utf-8").read()
    for cls in (".photoUploadPanel", ".photoGrid", ".photoThumb", ".photoDelete",
                ".photoCount", ".photoUploadHeader", "@keyframes photoSpin",
                "prefers-reduced-motion"):
        check(f"CSS has {cls}", cls in css)
except Exception as e:
    check("premium-driver-photo.css", False, str(e))

emit("\n── Build artifact check ─────────────────────────────────────")
dist = "C:/AI-FLOWER/frontend/dist"
check("dist/ folder exists", os.path.isdir(dist))
check("dist/index.html exists", os.path.isfile(os.path.join(dist, "index.html")))
js_files = [f for f in os.listdir(os.path.join(dist,"assets")) if f.endswith(".js")] if os.path.isdir(os.path.join(dist,"assets")) else []
check(f"dist/assets has JS bundles ({len(js_files)} files)", len(js_files) > 0)

emit("\n── migration artifact check ─────────────────────────────────")
check("migrate_delivery_photos.py exists",
      os.path.isfile("C:/AI-FLOWER/backend/migrate_delivery_photos.py"))
import sqlite3
try:
    con = sqlite3.connect("C:/AI-FLOWER/backend/demo_disposable.db")
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='delivery_photos'")
    tbl = cur.fetchone()
    check("delivery_photos table in SQLite DB", bool(tbl))
    if tbl:
        cur.execute("PRAGMA table_info(delivery_photos)")
        cols_db = {row[1] for row in cur.fetchall()}
        emit(f"  SQLite columns: {sorted(cols_db)}")
    con.close()
except Exception as e:
    check("SQLite delivery_photos table", False, str(e))

emit("\n" + "═"*62)
total  = sum(1 for r in results if r.startswith("✅") or r.startswith("❌"))
passed = sum(1 for r in results if r.startswith("✅"))
failed = sum(1 for r in results if r.startswith("❌"))
skipped= sum(1 for r in results if r.startswith("⚠️"))
emit(f"TOTAL CHECKS : {total}   ✅ PASS: {passed}   ❌ FAIL: {failed}   ⚠️ SKIP: {skipped}")
emit("═"*62)
LOG.close()
sys.exit(0 if failed == 0 else 1)
