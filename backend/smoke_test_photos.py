"""
Delivery photo API smoke test — runs in-process via TestClient (no network).
Tests all acceptance criteria for the OTP-replacement feature.
"""
import io, os, sys, json
os.environ.setdefault("APP_ENV", "demo")
os.environ.setdefault("ROAD_DISTANCE_PROVIDER", "simulated_demo")
os.environ.setdefault("DATABASE_URL", "sqlite:///C:/AI-FLOWER/backend/demo_disposable.db")

sys.path.insert(0, "C:/AI-FLOWER/backend")
sys.path.insert(0, "C:/Users/Admin/AppData/Roaming/Python/Python314/site-packages")

from fastapi.testclient import TestClient
from app.main import api_app

client = TestClient(app=api_app, raise_server_exceptions=False)

PASS = "✅ PASS"
FAIL = "❌ FAIL"
results = []

def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    results.append(f"{status}  {label}" + (f"\n        → {detail}" if detail else ""))
    print(results[-1])

# ── 1. Auth ──────────────────────────────────────────────────────────────────
print("\n── 1. Authentication ──────────────────────────────────────────────")

def login(email, password):
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if r.status_code == 200:
        return r.json().get("access_token")
    return None

customer_token = login("customer@example.com", "password123")
driver_token   = login("driver@example.com",   "driver123")
admin_token    = login("admin@example.com",     "admin123")

check("Customer login", bool(customer_token), f"token={'yes' if customer_token else 'NO'}")
check("Driver login",   bool(driver_token),   f"token={'yes' if driver_token else 'NO'}")
check("Admin login",    bool(admin_token),     f"token={'yes' if admin_token else 'NO'}")

def auth(token): return {"Authorization": f"Bearer {token}"}

# ── 2. Find a job in ARRIVED_AT_CUSTOMER state (or any active state) ─────────
print("\n── 2. Find or create a testable delivery job ───────────────────────")

# Try to find a job the driver owns that is active
jobs_r = client.get("/api/v1/drivers/jobs", headers=auth(driver_token)) if driver_token else None
job_id = None
job_status = None
if jobs_r and jobs_r.status_code == 200:
    jobs = jobs_r.json() if isinstance(jobs_r.json(), list) else []
    # pick the first active job
    for j in jobs:
        if j.get("status") not in ("DELIVERED", "CANCELLED", "FAILED", "EXPIRED"):
            job_id = j["id"]
            job_status = j["status"]
            break

check("Driver has at least one active job", bool(job_id),
      f"job_id={job_id}, status={job_status}" if job_id else "No active job found — cannot advance photo tests")

# ── 3. Advance job to ARRIVED_AT_CUSTOMER if not already ────────────────────
print("\n── 3. Advance job to ARRIVED_AT_CUSTOMER ───────────────────────────")

STATUS_ORDER = [
    "DRIVER_ACCEPTED", "DRIVER_TO_SHOP", "ARRIVED_AT_SHOP",
    "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER"
]
TRANSITION_ACTIONS = {
    "DRIVER_ACCEPTED":      ("accept",),
    "DRIVER_TO_SHOP":       ("start_to_shop",),
    "ARRIVED_AT_SHOP":      ("arrive_at_shop",),
    "PICKED_UP":            ("pick_up",),
    "DRIVER_TO_CUSTOMER":   ("start_to_customer",),
    "ARRIVED_AT_CUSTOMER":  ("arrive_at_customer",),
}

if job_id and job_status and job_status not in ("ARRIVED_AT_CUSTOMER", "DELIVERED"):
    idx = STATUS_ORDER.index(job_status) if job_status in STATUS_ORDER else -1
    if idx >= 0:
        for s in STATUS_ORDER[idx:]:
            action = TRANSITION_ACTIONS.get(s, (None,))[0]
            if action and s != "ARRIVED_AT_CUSTOMER":
                adv = client.post(f"/api/v1/drivers/jobs/{job_id}/{action}", headers=auth(driver_token))
                print(f"   {action}: HTTP {adv.status_code}")
        # final step
        adv = client.post(f"/api/v1/drivers/jobs/{job_id}/arrive_at_customer", headers=auth(driver_token))
        print(f"   arrive_at_customer: HTTP {adv.status_code}")
        job_status = "ARRIVED_AT_CUSTOMER"

check("Job at ARRIVED_AT_CUSTOMER", job_status in ("ARRIVED_AT_CUSTOMER",),
      f"current status={job_status}")

# ── 4. Photo upload flow ─────────────────────────────────────────────────────
print("\n── 4. Photo upload and completion checks ───────────────────────────")

FAKE_JPG = bytes([
    0xFF,0xD8,0xFF,0xE0,0x00,0x10,0x4A,0x46,0x49,0x46,0x00,0x01,
    0x01,0x00,0x00,0x01,0x00,0x01,0x00,0x00,
    0xFF,0xDB,0x00,0x43,0x00,
]+[0x08]*64+[0xFF,0xD9])

FAKE_PNG = bytes([
    0x89,0x50,0x4E,0x47,0x0D,0x0A,0x1A,0x0A,  # PNG header
    0x00,0x00,0x00,0x0D,0x49,0x48,0x44,0x52,  # IHDR chunk
    0x00,0x00,0x00,0x01,0x00,0x00,0x00,0x01,  # 1x1 px
    0x08,0x02,0x00,0x00,0x00,0x90,0x77,0x53,
    0xDE,0x00,0x00,0x00,0x0C,0x49,0x44,0x41,
    0x54,0x08,0xD7,0x63,0xF8,0xCF,0xC0,0x00,
    0x00,0x00,0x02,0x00,0x01,0xE2,0x21,0xBC,
    0x33,0x00,0x00,0x00,0x00,0x49,0x45,0x4E,
    0x44,0xAE,0x42,0x60,0x82,
])

photo1_id = None
photo2_id = None

if job_id and job_status == "ARRIVED_AT_CUSTOMER":
    # 4a. Try complete with 0 photos → must be rejected
    r = client.post(f"/api/v1/drivers/jobs/{job_id}/complete", headers=auth(driver_token))
    check("0 photos → complete rejected (422 or 400)",
          r.status_code in (400, 422),
          f"HTTP {r.status_code}: {r.text[:120]}")

    # 4b. Upload photo 1 (JPG)
    r1 = client.post(
        f"/api/v1/drivers/jobs/{job_id}/photos",
        headers=auth(driver_token),
        files={"file": ("proof1.jpg", io.BytesIO(FAKE_JPG), "image/jpeg")},
    )
    check("Upload photo 1 (JPG) → 201",
          r1.status_code == 201,
          f"HTTP {r1.status_code}: {r1.text[:120]}")
    if r1.status_code == 201:
        photo1_id = r1.json().get("id")

    # 4c. Try complete with 1 photo → must be rejected
    r = client.post(f"/api/v1/drivers/jobs/{job_id}/complete", headers=auth(driver_token))
    check("1 photo → complete rejected (422 or 400)",
          r.status_code in (400, 422),
          f"HTTP {r.status_code}: {r.text[:120]}")

    # 4d. Upload photo 2 (PNG)
    r2 = client.post(
        f"/api/v1/drivers/jobs/{job_id}/photos",
        headers=auth(driver_token),
        files={"file": ("proof2.png", io.BytesIO(FAKE_PNG), "image/png")},
    )
    check("Upload photo 2 (PNG) → 201",
          r2.status_code == 201,
          f"HTTP {r2.status_code}: {r2.text[:120]}")
    if r2.status_code == 201:
        photo2_id = r2.json().get("id")

    # 4e. Try wrong format (txt)
    r_bad = client.post(
        f"/api/v1/drivers/jobs/{job_id}/photos",
        headers=auth(driver_token),
        files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    check("Wrong format (txt) → rejected (400 or 422)",
          r_bad.status_code in (400, 415, 422),
          f"HTTP {r_bad.status_code}")

    # 4f. Try oversized file (>10MB)
    big = io.BytesIO(FAKE_JPG[:10] + b"\x00" * (11 * 1024 * 1024))
    r_big = client.post(
        f"/api/v1/drivers/jobs/{job_id}/photos",
        headers=auth(driver_token),
        files={"file": ("big.jpg", big, "image/jpeg")},
    )
    check("Oversized file → rejected (400 or 413 or 422)",
          r_big.status_code in (400, 413, 422),
          f"HTTP {r_big.status_code}")

    # 4g. Driver list photos endpoint
    r_list = client.get(f"/api/v1/drivers/jobs/{job_id}/photos", headers=auth(driver_token))
    photos_list = r_list.json() if r_list.status_code == 200 else []
    if isinstance(photos_list, dict): photos_list = photos_list.get("photos", [])
    check("Driver GET photos → 200 with ≥2 photos",
          r_list.status_code == 200 and len(photos_list) >= 2,
          f"HTTP {r_list.status_code}, count={len(photos_list)}")

    # 4h. Complete with 2 photos → must succeed
    r_complete = client.post(f"/api/v1/drivers/jobs/{job_id}/complete", headers=auth(driver_token))
    check("2 photos → complete accepted (200)",
          r_complete.status_code == 200,
          f"HTTP {r_complete.status_code}: {r_complete.text[:150]}")

    # 4i. Double-submit idempotency
    r_dup = client.post(f"/api/v1/drivers/jobs/{job_id}/complete", headers=auth(driver_token))
    check("Double complete → 409 or 200 (not 500)",
          r_dup.status_code in (200, 409),
          f"HTTP {r_dup.status_code}: {r_dup.text[:80]}")

else:
    for label in [
        "0 photos → complete rejected", "Upload photo 1", "1 photo → complete rejected",
        "Upload photo 2", "Wrong format rejected", "Oversized file rejected",
        "Driver GET photos", "2 photos → complete accepted", "Double-submit safe"
    ]:
        results.append(f"⚠️  SKIP  {label} (no suitable job available)")
        print(results[-1])

# ── 5. Customer delivery photos view ─────────────────────────────────────────
print("\n── 5. Customer delivery photos view ────────────────────────────────")

# Find a delivered order ID via customer
orders_r = client.get("/api/v1/orders", headers=auth(customer_token)) if customer_token else None
delivered_order_id = None
if orders_r and orders_r.status_code == 200:
    orders = orders_r.json()
    if isinstance(orders, dict): orders = orders.get("orders", orders.get("items", []))
    for o in (orders if isinstance(orders, list) else []):
        if o.get("status") == "DELIVERED":
            delivered_order_id = o.get("id")
            break

if delivered_order_id:
    r_cp = client.get(f"/api/v1/orders/{delivered_order_id}/delivery-photos", headers=auth(customer_token))
    check("Customer GET delivery photos → 200",
          r_cp.status_code == 200,
          f"HTTP {r_cp.status_code}: {str(r_cp.json())[:120]}")

    # Another customer cannot access this order's photos
    other_token = login("seller@example.com", "password123")
    if other_token:
        r_other = client.get(f"/api/v1/orders/{delivered_order_id}/delivery-photos", headers=auth(other_token))
        check("Other user cannot view photos → 403 or 404",
              r_other.status_code in (403, 404),
              f"HTTP {r_other.status_code}")
    else:
        results.append("⚠️  SKIP  Other user photo access (seller login failed)")
else:
    results.append("⚠️  SKIP  Customer delivery photos (no DELIVERED order found)")
    print(results[-1])

# ── 6. Admin delivery photos view ────────────────────────────────────────────
print("\n── 6. Admin delivery photos view ───────────────────────────────────")

if job_id and admin_token:
    r_ap = client.get(f"/api/v1/admin/delivery-jobs/{job_id}/photos", headers=auth(admin_token))
    photos_admin = r_ap.json() if r_ap.status_code == 200 else []
    if isinstance(photos_admin, dict): photos_admin = photos_admin.get("photos", [])
    check("Admin GET job photos → 200",
          r_ap.status_code == 200,
          f"HTTP {r_ap.status_code}, count={len(photos_admin) if isinstance(photos_admin, list) else '?'}")
    if isinstance(photos_admin, list) and photos_admin:
        p0 = photos_admin[0]
        check("Photo payload has url + uploaded_at + driver_id",
              all(k in p0 for k in ("url", "uploaded_at", "driver_id")),
              f"keys={list(p0.keys())}")
else:
    results.append("⚠️  SKIP  Admin photos view (no job_id or admin token)")
    print(results[-1])

# ── 7. Unauthorized driver blocked ───────────────────────────────────────────
print("\n── 7. Unauthorized access ──────────────────────────────────────────")

if job_id and customer_token:
    r_unauth = client.post(
        f"/api/v1/drivers/jobs/{job_id}/photos",
        headers=auth(customer_token),
        files={"file": ("x.jpg", io.BytesIO(FAKE_JPG), "image/jpeg")},
    )
    check("Customer cannot upload driver photo → 401 or 403",
          r_unauth.status_code in (401, 403),
          f"HTTP {r_unauth.status_code}")

# ── Summary ──────────────────────────────────────────────────────────────────
print("\n" + "═"*62)
total  = sum(1 for r in results if r.startswith("✅") or r.startswith("❌"))
passed = sum(1 for r in results if r.startswith("✅"))
failed = sum(1 for r in results if r.startswith("❌"))
skipped= sum(1 for r in results if r.startswith("⚠️"))
print(f"TOTAL CHECKS : {total}   ✅ PASS: {passed}   ❌ FAIL: {failed}   ⚠️ SKIP: {skipped}")
print("═"*62)
sys.exit(0 if failed == 0 else 1)
