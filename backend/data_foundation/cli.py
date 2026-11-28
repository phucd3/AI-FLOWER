from __future__ import annotations

import argparse
import json
from pathlib import Path

from data_foundation.core import TABLES, analytics, extract, quality, read_table


def load_folder(folder: Path) -> dict[str, list[dict]]:
    return {table: read_table(folder / f"{table}.json") if (folder / f"{table}.json").exists() else read_table(folder / f"{table}.csv") for table in TABLES}


def synthetic(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    sample = {
        "users": [{"id": 1, "created_at": "2026-10-31T08:00:00Z"}],
        "sellers": [{"id": 2, "user_id": 1, "verification_status": "APPROVED"}],
        "shops": [{"id": 3, "seller_id": 2, "name": "Demo Flower Shop"}],
        "products": [{"id": 4, "shop_id": 3, "name": "Rose Bouquet"}],
        "product_variants": [{"id": 5, "product_id": 4, "product_name": "Rose Bouquet", "stock_quantity": 8}],
        "inventory_batches": [{"id": 6, "variant_id": 5, "product_name": "Rose Bouquet", "received_at": "2026-10-31T08:00:00Z", "expires_at": "2026-11-05", "quantity": 10, "available_quantity": 8, "wasted_quantity": 1, "status": "ACTIVE"}],
        "orders": [
            {"id": 7, "customer_id": 1, "created_at": "2026-10-31T09:00:00Z", "status": "DELIVERED", "payment_status": "PAID", "subtotal": "200000", "discount_amount": "0", "delivery_fee": "20000", "total_amount": "220000"},
            {"id": 8, "customer_id": 1, "created_at": "2026-10-31T10:00:00Z", "status": "DELIVERING", "payment_status": "UNPAID", "subtotal": "100000", "discount_amount": "0", "delivery_fee": "20000", "total_amount": "120000"}],
        "order_items": [
            {"id": 9, "order_id": 7, "seller_id": 2, "shop_id": 3, "shop_name": "Demo Flower Shop", "product_id": 4, "variant_id": 5, "product_name": "Rose Bouquet", "variant_name": "12 stems", "quantity": 2, "unit_price": "100000", "line_total": "200000"},
            {"id": 10, "order_id": 8, "seller_id": 2, "shop_id": 3, "shop_name": "Demo Flower Shop", "product_id": 4, "variant_id": 5, "product_name": "Rose Bouquet", "variant_name": "12 stems", "quantity": 1, "unit_price": "100000", "line_total": "100000"}],
        "deliveries": [{"id": 11, "seller_order_id": 12, "shop_id": 3, "status": "DELIVERED"}],
        "payments": [{"id": 13, "order_id": 7, "method": "COD", "amount": "220000", "status": "PAID", "paid_at": "2026-10-31T11:00:00Z"}, {"id": 14, "order_id": 8, "method": "COD", "amount": "120000", "status": "PENDING", "paid_at": None}],
        "delivery_events": [{"id": 15, "delivery_id": 11, "delivery_job_id": 16, "event_type": "DELIVERED", "to_status": "DELIVERED", "created_at": "2026-10-31T11:00:00Z"}],
    }
    for table, rows in sample.items():
        (folder / f"{table}.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only AI FLOWER file-based data foundation prototype")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("synthetic"); p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("extract"); p.add_argument("--source", type=Path, required=True); p.add_argument("--out", type=Path, required=True); p.add_argument("--tables", nargs="+"); p.add_argument("--since")
    p = sub.add_parser("quality"); p.add_argument("--data", type=Path, required=True); p.add_argument("--out", type=Path)
    p = sub.add_parser("analytics"); p.add_argument("--data", type=Path, required=True); p.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "synthetic":
        synthetic(args.out); print(f"Synthetic data written: {args.out}")
    elif args.command == "extract":
        manifest = extract(args.source, args.out, args.tables, args.since); print(json.dumps(manifest, indent=2))
    elif args.command == "quality":
        result = {"checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), "checks": quality(load_folder(args.data))}
        body = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.out: args.out.parent.mkdir(parents=True, exist_ok=True); args.out.write_text(body, encoding="utf-8")
        print(body)
        if any(c["result"] == "FAIL" for c in result["checks"]): raise SystemExit(1)
    else:
        result = analytics(load_folder(args.data)); args.out.parent.mkdir(parents=True, exist_ok=True); args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"); print(f"Analytics written: {args.out}")


if __name__ == "__main__":
    main()
