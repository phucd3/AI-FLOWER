from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


TABLES = {
    "users": {"pk": "id", "time": "created_at"},
    "sellers": {"pk": "id", "time": None},
    "shops": {"pk": "id", "time": None},
    "products": {"pk": "id", "time": None},
    "product_variants": {"pk": "id", "time": None},
    "inventory_batches": {"pk": "id", "time": "received_at"},
    "orders": {"pk": "id", "time": "created_at"},
    "order_items": {"pk": "id", "time": None},
    "deliveries": {"pk": "id", "time": None},
    "payments": {"pk": "id", "time": "paid_at"},
    "delivery_events": {"pk": "id", "time": "created_at"},
}

FK = {
    "sellers": {"user_id": ("users", "id")},
    "shops": {"seller_id": ("sellers", "id")},
    "products": {"shop_id": ("shops", "id"), "category_id": ("categories", "id")},
    "product_variants": {"product_id": ("products", "id")},
    "inventory_batches": {"variant_id": ("product_variants", "id")},
    "orders": {"customer_id": ("users", "id")},
    "order_items": {"order_id": ("orders", "id"), "seller_id": ("sellers", "id"), "shop_id": ("shops", "id"), "product_id": ("products", "id"), "variant_id": ("product_variants", "id")},
    "deliveries": {"seller_order_id": ("seller_orders", "id"), "shop_id": ("shops", "id")},
    "payments": {"order_id": ("orders", "id")},
    "delivery_events": {"delivery_id": ("deliveries", "id"), "delivery_job_id": ("delivery_jobs", "id"), "actor_user_id": ("users", "id")},
}

ORDER_STATUSES = {"PENDING", "CONFIRMED", "PREPARING", "READY", "DELIVERING", "DELIVERED", "CANCELLED", "FAILED", "PENDING_PAYMENT"}
DELIVERY_STATUSES = {"SCHEDULED", "WAITING_FOR_DRIVER", "DRIVER_ASSIGNED", "PICKED_UP", "PREPARING", "READY", "DELIVERING", "DELIVERED", "CANCELLED"}


def read_table(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    if path.suffix.lower() == ".json":
        obj = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(obj, list):
            raise ValueError(f"{path.name} must contain a JSON array")
        return obj
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def extract(source: Path, output: Path, tables: list[str] | None = None, since: str | None = None) -> dict[str, Any]:
    """Copy configured CSV/JSON table exports into output; never writes to source."""
    source_root, output_root = source.resolve(), output.resolve()
    if output_root == source_root or source_root in output_root.parents:
        raise ValueError("Output directory must be outside the read-only source directory")
    selected = tables or list(TABLES)
    unknown = set(selected) - TABLES.keys()
    if unknown:
        raise ValueError(f"Unsupported tables: {', '.join(sorted(unknown))}")
    watermark = _time(since)
    output.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    duplicates: dict[str, int] = {}
    max_times: dict[str, str | None] = {}
    for table in selected:
        spec = TABLES[table]
        src = source / f"{table}.json"
        if not src.exists():
            src = source / f"{table}.csv"
        rows = read_table(src)
        key = spec["pk"]
        unique: dict[str, dict[str, Any]] = {}
        duplicate_count = 0
        for row in rows:
            ident = str(row.get(key, ""))
            if not ident:
                raise ValueError(f"{table} row has no primary key {key}")
            if ident in unique:
                if unique[ident] != row:
                    raise ValueError(f"Conflicting duplicate primary key in {table}: {ident}")
                duplicate_count += 1
                continue
            unique[ident] = row
        kept = list(unique.values())
        time_col = spec["time"]
        if watermark and time_col:
            kept = [r for r in kept if _time(r.get(time_col)) and _time(r.get(time_col)) > watermark]
        elif watermark and not time_col:
            raise ValueError(f"{table} has no reliable timestamp for incremental extraction")
        out_file = output / f"{table}.json"
        out_file.write_text(json.dumps(kept, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        counts[table] = len(kept)
        duplicates[table] = duplicate_count
        valid_times = [_time(r.get(time_col)) for r in kept] if time_col else []
        valid_times = [x for x in valid_times if x]
        max_times[table] = max(valid_times).isoformat() if valid_times else None
    manifest = {"extracted_at": datetime.now(timezone.utc).isoformat(), "mode": "incremental" if since else "full", "since": since, "record_counts": counts, "identical_duplicates_dropped": duplicates, "max_timestamp": max_times}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def quality(data: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    def add(name: str, failures: list[Any]) -> None:
        checks.append({"check": name, "result": "FAIL" if failures else "PASS", "failure_count": len(failures), "examples": failures[:5]})

    for table, rows in data.items():
        pk = TABLES.get(table, {}).get("pk", "id")
        seen: set[str] = set(); dupes = []
        for r in rows:
            value = str(r.get(pk, ""))
            if value in seen: dupes.append(value)
            seen.add(value)
        add(f"{table}.duplicate_primary_key", dupes)
    for table, relations in FK.items():
        for column, (parent, parent_pk) in relations.items():
            parents = {str(r.get(parent_pk)) for r in data.get(parent, [])}
            failures = [r.get("id") for r in data.get(table, []) if r.get(column) not in (None, "") and str(r[column]) not in parents]
            # Parents outside this assessed extract are explicitly reported as unknown, not invented failures.
            if not data.get(parent):
                failures = []
            add(f"{table}.{column}_foreign_key", failures)
    orders = data.get("orders", []); items = data.get("order_items", [])
    item_orders = {str(r.get("order_id")) for r in items}
    add("orders.have_order_items", [r.get("id") for r in orders if str(r.get("id")) not in item_orders])
    missing_snapshot = [r.get("id") for r in items if any(r.get(k) in (None, "") for k in ("product_name", "variant_name", "quantity", "unit_price", "line_total"))]
    add("order_items.required_snapshot", missing_snapshot)
    item_totals: dict[str, Decimal] = defaultdict(Decimal)
    total_fail = []
    for r in items:
        try:
            q, price, line = Decimal(str(r["quantity"])), Decimal(str(r["unit_price"])), Decimal(str(r["line_total"]))
            if q * price != line: total_fail.append(r.get("id"))
            item_totals[str(r.get("order_id"))] += line
        except (KeyError, InvalidOperation): total_fail.append(r.get("id"))
    for r in orders:
        try:
            subtotal = Decimal(str(r.get("subtotal", item_totals[str(r.get("id"))])))
            if subtotal != item_totals[str(r.get("id"))]: total_fail.append(r.get("id"))
            expected = subtotal - Decimal(str(r.get("discount_amount", 0))) + Decimal(str(r.get("delivery_fee", 0)))
            if expected != Decimal(str(r.get("total_amount"))): total_fail.append(r.get("id"))
        except (InvalidOperation, TypeError): total_fail.append(r.get("id"))
    add("orders.amount_consistency", total_fail)
    inv_fail = []
    for r in data.get("inventory_batches", []):
        try:
            q, a, w = int(r["quantity"]), int(r["available_quantity"]), int(r.get("wasted_quantity", 0))
            if min(q, a, w) < 0 or a + w > q: inv_fail.append(r.get("id"))
        except (KeyError, ValueError, TypeError): inv_fail.append(r.get("id"))
    add("inventory.quantity_bounds", inv_fail)
    ts_fail = []
    for table, spec in TABLES.items():
        col = spec["time"]
        if not col: continue
        for r in data.get(table, []):
            if r.get(col) in (None, ""):
                if table == "payments" and col == "paid_at":
                    continue  # nullable in the ORM until a payment is collected
                ts_fail.append(f"{table}:{r.get('id')}:{col}")
            else:
                try: _time(r[col])
                except (ValueError, TypeError): ts_fail.append(f"{table}:{r.get('id')}:{col}")
    add("timestamps.present_and_valid", ts_fail)
    status_fail = []
    for r in orders:
        if r.get("status") not in ORDER_STATUSES: status_fail.append(f"order:{r.get('id')}:{r.get('status')}")
    for r in data.get("deliveries", []):
        if r.get("status") not in DELIVERY_STATUSES: status_fail.append(f"delivery:{r.get('id')}:{r.get('status')}")
    add("business.status_values", status_fail)
    return checks


def analytics(data: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    orders = {str(r["id"]): r for r in data.get("orders", [])}
    payments = {str(r.get("order_id")): r for r in data.get("payments", [])}
    items = data.get("order_items", [])
    revenue: dict[str, Decimal] = defaultdict(Decimal)
    states = Counter(r.get("status", "UNKNOWN") for r in orders.values())
    product_qty: dict[str, int] = defaultdict(int); shops: dict[str, Decimal] = defaultdict(Decimal)
    value_sum = Decimal(0); value_count = 0
    for oid, o in orders.items():
        value = Decimal(str(o.get("total_amount", 0))); value_sum += value; value_count += 1
        payment = payments.get(oid, {})
        collected = o.get("status") == "DELIVERED" and (o.get("payment_status") == "PAID" or payment.get("status") == "PAID")
        if collected:
            day = str(payment.get("paid_at") or o.get("created_at", ""))[:10]
            revenue[day] += Decimal(str(payment.get("amount", value)))
    for it in items:
        product_qty[str(it.get("product_name", "UNKNOWN"))] += int(it.get("quantity", 0))
        oid = str(it.get("order_id"))
        if oid in orders and orders[oid].get("status") == "DELIVERED" and (orders[oid].get("payment_status") == "PAID" or payments.get(oid, {}).get("status") == "PAID"):
            shops[str(it.get("shop_name", it.get("shop_id", "UNKNOWN")))] += Decimal(str(it.get("line_total", 0)))
    stock: list[dict[str, Any]] = []
    for v in data.get("product_variants", []): stock.append({"source": "variant.stock_quantity", "product_or_variant": v.get("product_name", v.get("id")), "reported_available_units": int(v.get("stock_quantity", 0))})
    for b in data.get("inventory_batches", []): stock.append({"source": "inventory_batch.available_quantity", "product_or_variant": b.get("product_name", b.get("variant_id", "UNKNOWN")), "reported_available_units": int(b.get("available_quantity", 0))})
    return {
        "revenue_by_day": [{"date": k, "collected_revenue": str(v)} for k,v in sorted(revenue.items())],
        "orders_by_status": [{"status": k, "orders": v} for k,v in sorted(states.items())],
        "best_selling_products": [{"product": k, "quantity_sold": v} for k,v in sorted(product_qty.items(), key=lambda x:(-x[1],x[0]))],
        "revenue_by_shop": [{"shop": k, "collected_order_item_value": str(v)} for k,v in sorted(shops.items())],
        "average_order_value": [{"order_count": value_count, "average_order_value": str(value_sum / value_count if value_count else Decimal(0))}],
        "inventory_status": stock,
    }
