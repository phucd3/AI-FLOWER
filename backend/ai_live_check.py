"""Live check of every AI endpoint of the running backend."""
import json
import uuid
import urllib.request
import urllib.error
from io import BytesIO

from PIL import Image, ImageDraw

BASE = "http://localhost:8000/api/v1"
ROOT = "http://localhost:8000"
report = []


def log(*parts):
    report.append(" ".join(str(p) for p in parts))


def call(method, path, token=None, payload=None, multipart_body=None, root=False):
    headers = {}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    if multipart_body is not None:
        data = multipart_body[1]
        headers["Content-Type"] = f"multipart/form-data; boundary={multipart_body[0]}"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request((ROOT if root else BASE) + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw[:200]
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except json.JSONDecodeError:
            return error.code, raw[:200].decode(errors="replace")
    except Exception as error:  # noqa: BLE001
        return 0, str(error)


def mp_file(field, filename, content, ctype, fields=None):
    boundary = "----flowerai" + uuid.uuid4().hex
    body = b""
    for key, value in (fields or {}).items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
        f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'
    ).encode()
    body += content + b"\r\n" + f"--{boundary}--\r\n".encode()
    return boundary, body


def png_bytes(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_flat(color):
    return png_bytes(Image.new("RGB", (240, 240), color))


def make_flower_on_white():
    image = Image.new("RGB", (400, 400), (252, 250, 247))
    draw = ImageDraw.Draw(image)
    draw.ellipse((120, 120, 280, 280), fill=(205, 45, 70))
    draw.ellipse((170, 170, 230, 230), fill=(250, 200, 60))
    return png_bytes(image)


def make_bouquet_photo():
    image = Image.new("RGB", (400, 400), (96, 138, 72))
    draw = ImageDraw.Draw(image)
    for cx, cy, color in [(150, 150, (225, 90, 130)), (250, 170, (240, 150, 175)), (200, 240, (235, 100, 120))]:
        draw.ellipse((cx - 45, cy - 45, cx + 45, cy + 45), fill=color)
    return png_bytes(image)


# --- live checks ---
status, health = call("GET", "/health", root=True)
log("1) /health ->", status, health)

status, spec = call("GET", "/openapi.json", root=True)
if status == 200 and isinstance(spec, dict):
    log("2) AI routes registered on the RUNNING server:", sorted(p for p in spec["paths"] if "ai" in p))
else:
    log("2) /openapi.json ->", status, str(spec)[:120])

status, login = call("POST", "/auth/login?username=seller@example.com&password=password123")
seller_token = login.get("access_token") if isinstance(login, dict) else None
log("3) seller login ->", status, "token:", "yes" if seller_token else "no")

status, login_c = call("POST", "/auth/login?username=customer@example.com&password=password123")
customer_token = login_c.get("access_token") if isinstance(login_c, dict) else None
log("   customer login ->", status, "token:", "yes" if customer_token else "no")

status, body = call("GET", "/seller/ai/insights", token=seller_token)
log("4) GET /seller/ai/insights (seller) ->", status)
log("   body:", json.dumps(body, ensure_ascii=False)[:300] if isinstance(body, (dict, list)) else str(body)[:220])

status, body = call("GET", "/seller/ai/insights", token=customer_token)
log("   same call with customer token ->", status, str(body)[:110])

for message in ["hoa hồng đỏ dưới 500k", "so sánh các mẫu phù hợp", "shop nào ở Hà Nội", "tư vấn hoa sinh nhật"]:
    status, body = call("POST", "/ai/chat", payload={"message": message, "conversation": [], "max_products": 3})
    if isinstance(body, dict):
        log(f"5) /ai/chat [{message}] -> {status} intent={body.get('intent')} products={len(body.get('products') or [])}")
        log("   reply:", str(body.get("reply"))[:95])
    else:
        log(f"5) /ai/chat [{message}] -> {status} {str(body)[:110]}")

images = [
    ("đỏ đặc", "flat-red.png", make_flat((220, 40, 60))),
    ("vàng đặc", "flat-yellow.png", make_flat((250, 205, 60))),
    ("hoa hồng đỏ trên nền trắng", "flower-white.png", make_flower_on_white()),
    ("bó hoa nền lá xanh", "bouquet-green.png", make_bouquet_photo()),
]
for label, filename, content in images:
    status, body = call("POST", "/ai/image-search", multipart_body=mp_file("file", filename, content, "image/png", {"conversation": "[]"}))
    if isinstance(body, dict):
        first = (body.get("products") or [{}])[0]
        log(f"6) ảnh [{label}] -> {status} intent={body.get('intent')} products={len(body.get('products') or [])}")
        log("   reply:", str(body.get("reply"))[:100])
        log(f"   top: {first.get('name')} | color={first.get('color')} | reason={first.get('recommendation_reason')}")
    else:
        log(f"6) ảnh [{label}] -> {status} {str(body)[:130]}")

status, body = call("POST", "/ai/image-search", multipart_body=mp_file("file", "notes.txt", b"not an image", "text/plain", {}))
log("7) image-search với file text ->", status, str(body)[:140])

status, body = call("POST", "/seller/ai/product-copy", token=seller_token, payload={"name": "Bó hồng đỏ", "flower_type": "Hoa hồng", "color": "Đỏ", "occasion": "Tình yêu", "variant_names": ["10 bông", "20 bông"]})
log("8) /seller/ai/product-copy ->", status, str(body)[:150])

status, products = call("GET", "/products")
if isinstance(products, list):
    with_color = [p for p in products if (p.get("color") or "").strip()]
    log(f"9) catalogue: {len(products)} sản phẩm, {len(with_color)} có metadata 'color'")
    log("   colors:", sorted({(p.get("color") or "").strip() for p in with_color}))

with open("ai-check-report.txt", "w", encoding="utf-8") as handle:
    handle.write("\n".join(report) + "\n")
print("report written")
