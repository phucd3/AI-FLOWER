"""Extra synthetic data and persisted postconditions for the customer checkout browser journey."""
from decimal import Decimal


def add_checkout_fixture(db):
    from app.models import Voucher
    db.add(Voucher(code="FLOWER25", name="Checkout fixture", discount_type="FIXED",
                   discount_value=25000, scope="PLATFORM", per_customer_limit=1))


def verify_checkout():
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.models import (
        AvailabilityCalendar, CartItem, InventoryBatch, Order, ProductVariant, Voucher,
        VoucherRedemption, Wallet, WalletTransaction,
    )
    with SessionLocal() as db:
        placed = db.query(Order).filter_by(voucher_code="FLOWER25").order_by(Order.id).all()
        assert len(placed) == 2
        wallet_order, cod_order = placed
        for order in placed:
            assert order.subtotal == 450000 and order.discount_amount == 25000
            assert order.delivery_fee > 0 and order.delivery_distance_source == "SIMULATED"
            assert order.total_amount == order.payment.amount == 425000 + order.delivery_fee
            assert len(order.seller_orders) == 1 and order.seller_orders[0].subtotal == 425000
        assert wallet_order.status == "CANCELLED" and wallet_order.payment.method == "WALLET"
        assert wallet_order.payment_status == wallet_order.payment.status == "REFUNDED"
        assert cod_order.payment.method == "COD" and (cod_order.payment_status, cod_order.payment.status) == ("UNPAID", "PENDING")
        assert cod_order.delivery_fee == wallet_order.delivery_fee * Decimal("0.6")
        assert wallet_order.seller_orders[0].delivery.delivery_type == "EXPRESS"
        assert cod_order.seller_orders[0].delivery.delivery_type == "STANDARD"
        ledger = db.query(WalletTransaction).filter_by(wallet_id=1).order_by(WalletTransaction.id).all()
        assert [tx.tx_type for tx in ledger] == ["TOPUP", "PAYMENT", "REFUND"]
        assert ledger[1].reference_id == ledger[2].reference_id == str(wallet_order.id)
        assert ledger[1].amount == ledger[2].amount == wallet_order.total_amount
        assert ledger[1].balance_after == Decimal("1000000") - wallet_order.total_amount
        assert ledger[2].balance_after == db.get(Wallet, 1).balance == 1000000
        assert db.query(Voucher).filter_by(code="FLOWER25").one().used_count == 1
        assert db.query(VoucherRedemption).one().order_id == cod_order.id
        assert db.query(CartItem).count() == 0
        # This variant is batch-managed. Its fallback stock is not debited as well.
        assert db.get(ProductVariant, 1).stock_quantity == 100
        assert db.query(InventoryBatch).filter_by(variant_id=1).one().available_quantity == 99
        assert db.query(AvailabilityCalendar).filter_by(variant_id=1).one().reserved_quantity == 1
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []
        assert db.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
        print(f"PASS persisted checkout/refund ledger, stock, capacity, voucher and COD; "
              f"goods 450000, discount 25000, delivery {cod_order.delivery_fee}, total {cod_order.total_amount}")
