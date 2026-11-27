import json

import pytest

from data_foundation.cli import synthetic
from data_foundation.core import analytics, extract, quality, read_table


def test_synthetic_quality_and_analytics(tmp_path):
    source = tmp_path / "synthetic"
    synthetic(source)
    data = {p.stem: read_table(p) for p in source.glob("*.json")}
    assert all(x["result"] == "PASS" for x in quality(data))
    reports = analytics(data)
    assert reports["revenue_by_day"] == [{"date": "2026-10-31", "collected_revenue": "220000"}]
    assert reports["average_order_value"] == [{"order_count": 2, "average_order_value": "170000"}]
    assert reports["best_selling_products"][0]["quantity_sold"] == 3


def test_extract_deduplicates_identical_pk_and_never_changes_source(tmp_path):
    source, output = tmp_path / "src", tmp_path / "out"
    source.mkdir()
    rows = [{"id": 1, "created_at": "2026-01-01T00:00:00Z"}] * 2
    (source / "users.json").write_text(json.dumps(rows))
    before = (source / "users.json").read_bytes()
    manifest = extract(source, output, ["users"])
    assert manifest["record_counts"]["users"] == 1
    assert manifest["identical_duplicates_dropped"]["users"] == 1
    assert (source / "users.json").read_bytes() == before


def test_extract_rejects_conflicting_duplicate_primary_keys(tmp_path):
    source = tmp_path / "src"; source.mkdir()
    (source / "users.json").write_text(json.dumps([{"id": 1}, {"id": 1, "name": "different"}]))
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        extract(source, tmp_path / "out", ["users"])


def test_extract_refuses_output_inside_source(tmp_path):
    source = tmp_path / "src"; source.mkdir()
    (source / "users.json").write_text(json.dumps([{"id": 1}]))
    with pytest.raises(ValueError, match="outside the read-only source"):
        extract(source, source / "extracted", ["users"])


def test_incremental_filters_strictly_after_watermark(tmp_path):
    source = tmp_path / "src"; source.mkdir()
    (source / "orders.json").write_text(json.dumps([
        {"id": 1, "created_at": "2026-01-01T00:00:00Z"},
        {"id": 2, "created_at": "2026-01-02T00:00:00Z"},
    ]))
    extract(source, tmp_path / "out", ["orders"], "2026-01-01T00:00:00Z")
    assert [r["id"] for r in read_table(tmp_path / "out" / "orders.json")] == [2]


def test_incremental_rejects_table_without_reliable_watermark(tmp_path):
    source = tmp_path / "source"; source.mkdir()
    with pytest.raises(ValueError, match="no reliable timestamp"):
        extract(source, tmp_path / "out", ["products"], "2026-01-01T00:00:00Z")


def test_quality_finds_duplicate_fk_snapshot_amount_inventory_timestamp_and_status():
    data = {
        "users": [{"id": 1, "created_at": "bad"}, {"id": 1, "created_at": "2026-01-01"}],
        "orders": [{"id": 2, "customer_id": 9, "created_at": "2026-01-01", "status": "WUT", "subtotal": "10", "discount_amount": "0", "delivery_fee": "0", "total_amount": "9"}],
        "order_items": [{"id": 3, "order_id": 2, "seller_id": 5, "shop_id": 6, "product_id": 7, "variant_id": 8, "product_name": "", "variant_name": "x", "quantity": 1, "unit_price": "10", "line_total": "11"}],
        "inventory_batches": [{"id": 4, "variant_id": 8, "received_at": "2026-01-01", "quantity": 2, "available_quantity": 3, "wasted_quantity": 0}],
        "deliveries": [{"id": 5, "status": "INVALID"}],
    }
    results = {r["check"]: r for r in quality(data)}
    assert results["users.duplicate_primary_key"]["result"] == "FAIL"
    assert results["orders.customer_id_foreign_key"]["result"] == "FAIL"
    assert results["order_items.required_snapshot"]["result"] == "FAIL"
    assert results["orders.amount_consistency"]["result"] == "FAIL"
    assert results["inventory.quantity_bounds"]["result"] == "FAIL"
    assert results["timestamps.present_and_valid"]["result"] == "FAIL"
    assert results["business.status_values"]["result"] == "FAIL"
