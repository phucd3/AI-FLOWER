import ast
from decimal import Decimal
from pathlib import Path
import unittest

from app.services.admin_summary_metrics import (
    aggregate_top_products,
    calculate_monetary_metrics,
    classify_payment_pair,
    completed_paid_order_ids,
)


class AdminSummaryMetricsTests(unittest.TestCase):
    def test_payment_pairs_detect_expected_paid_and_conflict(self):
        self.assertEqual(classify_payment_pair("PAID", "PAID"), "VERIFIED_PAID")
        self.assertEqual(classify_payment_pair("paid", "paid"), "VERIFIED_PAID")
        self.assertEqual(classify_payment_pair("UNPAID", "PENDING"), "EXPECTED_PENDING")
        self.assertEqual(classify_payment_pair("UNPAID", "PAID"), "REVIEW")
        self.assertEqual(classify_payment_pair("PAID", None), "REVIEW")

    def test_completed_paid_cohort_excludes_cancelled_unpaid_and_conflicting(self):
        rows = [
            {"order_id": 1, "order_status": "DELIVERED", "order_payment_status": "PAID", "payment_status": "PAID"},
            {"order_id": 2, "order_status": "CANCELLED", "order_payment_status": "PAID", "payment_status": "PAID"},
            {"order_id": 3, "order_status": "DELIVERED", "order_payment_status": "UNPAID", "payment_status": "PENDING"},
            {"order_id": 4, "order_status": "DELIVERED", "order_payment_status": "UNPAID", "payment_status": "PAID"},
            {"order_id": 5, "order_status": "PREPARING", "order_payment_status": "PAID", "payment_status": "PAID"},
        ]
        self.assertEqual(completed_paid_order_ids(rows), (1,))

    def test_money_uses_same_cohort_for_total_and_average(self):
        rows = [
            {"order_id": 1, "amount": "100.00", "currency_code": "VND"},
            {"order_id": 2, "amount": "200.00", "currency_code": "VND"},
        ]
        result = calculate_monetary_metrics(rows, "VND")
        self.assertTrue(result["available"])
        self.assertEqual(result["gmv"], Decimal("300.00"))
        self.assertEqual(result["average_order_value"], Decimal("150.00"))
        self.assertEqual(result["order_count"], 2)

    def test_empty_money_cohort_has_zero_total_and_no_average(self):
        result = calculate_monetary_metrics([], "VND")
        self.assertTrue(result["available"])
        self.assertEqual(result["gmv"], Decimal("0"))
        self.assertIsNone(result["average_order_value"])

    def test_empty_orders_have_empty_cohort_and_unconfirmed_currency_stays_unavailable(self):
        self.assertEqual(completed_paid_order_ids([]), ())

        result = calculate_monetary_metrics([], None)
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertIsNone(result["average_order_value"])
        self.assertEqual(result["reason"], "CURRENCY_UNCONFIRMED")

    def test_unconfirmed_currency_suppresses_money(self):
        result = calculate_monetary_metrics(
            [{"order_id": 1, "amount": "100", "currency_code": None}], None
        )
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertIsNone(result["average_order_value"])
        self.assertEqual(result["reason"], "CURRENCY_UNCONFIRMED")

    def test_mixed_currency_suppresses_money(self):
        rows = [
            {"order_id": 1, "amount": "100", "currency_code": "VND"},
            {"order_id": 2, "amount": "2", "currency_code": "USD"},
        ]
        result = calculate_monetary_metrics(rows, "VND")
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertEqual(result["reason"], "MISSING_OR_MIXED_CURRENCY")

    def test_missing_currency_on_a_row_suppresses_money(self):
        rows = [
            {"order_id": 1, "amount": "100", "currency_code": "VND"},
            {"order_id": 2, "amount": "200", "currency_code": None},
        ]
        result = calculate_monetary_metrics(rows, "VND")
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertIsNone(result["average_order_value"])
        self.assertEqual(result["reason"], "MISSING_OR_MIXED_CURRENCY")

    def test_zero_amount_behavior_is_characterized_but_not_business_approved(self):
        result = calculate_monetary_metrics(
            [{"order_id": 1, "amount": "0", "currency_code": "VND"}], "VND"
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["gmv"], Decimal("0"))
        self.assertEqual(result["average_order_value"], Decimal("0"))

    def test_missing_amount_suppresses_money(self):
        result = calculate_monetary_metrics(
            [{"order_id": 1, "amount": None, "currency_code": "VND"}], "VND"
        )
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertEqual(result["reason"], "MISSING_OR_INVALID_AMOUNT")

    def test_duplicate_order_ids_suppress_money(self):
        rows = [
            {"order_id": 1, "amount": "100", "currency_code": "VND"},
            {"order_id": 1, "amount": "200", "currency_code": "VND"},
        ]
        result = calculate_monetary_metrics(rows, "VND")
        self.assertFalse(result["available"])
        self.assertIsNone(result["gmv"])
        self.assertEqual(result["reason"], "MISSING_OR_DUPLICATE_ORDER_ID")

    def test_duplicate_product_ids_sum_and_same_names_remain_distinct_by_id(self):
        rows = [
            {"order_id": 1, "product_id": 10, "product_name": "Rose", "quantity": 2},
            {"order_id": 2, "product_id": 10, "product_name": "Rose", "quantity": 3},
            {"order_id": 3, "product_id": 11, "product_name": "Rose", "quantity": 4},
            {"order_id": 4, "product_id": 12, "product_name": "Tulip", "quantity": 9},
        ]
        result = aggregate_top_products(rows, (1, 2, 3))
        self.assertEqual(
            result,
            [
                {"product_id": 10, "product_name": "Rose", "quantity": 5},
                {"product_id": 11, "product_name": "Rose", "quantity": 4},
            ],
        )

    def test_missing_item_fields_or_nonpositive_quantity_suppresses_top_products(self):
        missing_quantity = [{"order_id": 1, "product_id": 10, "product_name": "Rose", "quantity": None}]
        missing_product = [{"order_id": 1, "product_id": None, "product_name": "Rose", "quantity": 1}]
        missing_name = [{"order_id": 1, "product_id": 10, "product_name": " ", "quantity": 1}]
        zero_quantity = [{"order_id": 1, "product_id": 10, "product_name": "Rose", "quantity": 0}]
        self.assertIsNone(aggregate_top_products(missing_quantity, (1,)))
        self.assertIsNone(aggregate_top_products(missing_product, (1,)))
        self.assertIsNone(aggregate_top_products(missing_name, (1,)))
        self.assertIsNone(aggregate_top_products(zero_quantity, (1,)))

    def test_empty_product_cohort_is_distinct_from_unavailable_product_data(self):
        self.assertEqual(aggregate_top_products([], ()), [])
        unsafe_rows = [
            {"order_id": 1, "product_id": 10, "product_name": "Rose", "quantity": None}
        ]
        self.assertIsNone(aggregate_top_products(unsafe_rows, (1,)))

    def test_admin_route_keeps_explicit_admin_guard(self):
        route_path = Path(__file__).parents[1] / "app" / "api" / "routes.py"
        module = ast.parse(route_path.read_text(encoding="utf-8"))
        route = next(
            node
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "admin_summary"
        )
        guards = [node for node in route.body if isinstance(node, ast.If)]
        self.assertTrue(guards)
        first_guard = guards[0]
        self.assertIsInstance(first_guard.test, ast.Compare)
        self.assertIsInstance(first_guard.test.left, ast.Attribute)
        self.assertEqual(first_guard.test.left.attr, "role")
        self.assertIsInstance(first_guard.test.left.value, ast.Name)
        self.assertEqual(first_guard.test.left.value.id, "user")
        self.assertIsInstance(first_guard.test.ops[0], ast.NotEq)
        self.assertEqual(first_guard.test.comparators[0].value, "ADMIN")
        exception_codes = [
            call.args[0].value
            for call in ast.walk(first_guard)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "HTTPException"
            and call.args
            and isinstance(call.args[0], ast.Constant)
        ]
        self.assertIn(403, exception_codes)


if __name__ == "__main__":
    unittest.main()
