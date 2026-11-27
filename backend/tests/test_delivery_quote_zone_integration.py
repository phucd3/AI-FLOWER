"""Tests for Delivery Quote Integration with Delivery Zones.

Verifies:
- Fail closed with 'zone_not_configured' when shop has no active zones.
- Outside radius rejection when distance exceeds all active zones.
- Smallest radius zone selection and metadata attachment in quote detail.
- Express tariff calculation remains unchanged.
- Standard uses the approved sixty-percent tariff; Fast uses Express pricing.
- Fail closed when coordinates are missing (HTTP 422).
"""

from datetime import date
from decimal import Decimal
import pytest
from fastapi import HTTPException
from unittest.mock import MagicMock

from app.api import routes
from app.models import DeliveryZone, Shop, User, Cart, CartItem, Product, ProductVariant
from app.services.delivery_tariff_service import (
    EXPRESS_FIXED_RATES_VND,
    EXPRESS_INCREMENT_AFTER_5_KM_VND,
)
from app.services.road_distance_service import SimulatedDemoRoadDistanceProvider


class TestDeliveryQuoteZoneIntegration:
    def test_missing_coordinates_fails_closed_422(self):
        """No coordinates provided must raise 422 immediately."""
        user = User(id=1, role="CUSTOMER")
        db = MagicMock()
        # Mock cart query
        cart = Cart(id=1, user_id=1, items=[])
        shop = Shop(id=10, name="Shop A", latitude=Decimal("10.77"), longitude=Decimal("106.69"),
                    express_enabled=True, fast_enabled=True, scheduled_enabled=True)
        product = Product(id=100, shop_id=10, shop=shop)
        cart_item = CartItem(id=1, cart_id=1, product_id=100, product=product, variant=ProductVariant(price=Decimal(100000)), quantity=1)
        cart.items = [cart_item]
        db.scalar.return_value = cart

        with pytest.raises(HTTPException) as exc_info:
            routes.delivery_quote(
                delivery_type="EXPRESS",
                latitude=None,
                longitude=None,
                address_id=None,
                user=user,
                db=db,
            )
        assert exc_info.value.status_code == 422
        assert "customer coordinates missing" in exc_info.value.detail

    def test_standard_scheduled_fast_use_approved_prices(self, monkeypatch):
        user = User(id=1, role="CUSTOMER")
        db = MagicMock()
        shop = Shop(id=10, name="Shop A", latitude=Decimal("10.77"), longitude=Decimal("106.69"),
                    express_enabled=True, fast_enabled=True, scheduled_enabled=True)
        product = Product(id=100, shop_id=10, shop=shop)
        cart_item = CartItem(id=1, cart_id=1, product_id=100, product=product, variant=ProductVariant(price=Decimal(100000)), quantity=1)
        cart = Cart(id=1, user_id=1, items=[cart_item])
        db.scalar.side_effect = lambda query: cart if "carts" in str(query).lower() or "cart" in str(query).lower() else 1

        monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal("2.0")))
        monkeypatch.setattr(routes, "_distance_source", lambda: "ROAD")
        monkeypatch.setattr(routes, "_shop_slot_state", lambda *args, **kwargs: (True, 0, 5, None))

        active_zone = DeliveryZone(id=1, shop_id=10, zone_name="Standard", radius_km=Decimal("10.0"), is_active=True)
        db.scalars.return_value.all.return_value = [active_zone]

        for dtype in ["STANDARD", "SCHEDULED"]:
            res = routes.delivery_quote(
                delivery_type=dtype,
                latitude=Decimal("10.78"),
                longitude=Decimal("106.70"),
                user=user,
                db=db,
            )
            assert res["tariff_status"] == "CONFIGURED"
            assert res["fee"] == 9000
            assert res["eligible"]

        fast = routes.delivery_quote(
                delivery_type="FAST",
                latitude=Decimal("10.78"),
                longitude=Decimal("106.70"),
                user=user,
                db=db,
            )
        assert fast["fee"] == 15000

    def test_zone_not_configured_fails_closed(self, monkeypatch):
        """When shop has no active delivery zones, quote must fail closed with zone_not_configured."""
        user = User(id=1, role="CUSTOMER")
        db = MagicMock()
        shop = Shop(
            id=10, name="Shop A",
            latitude=Decimal("10.77"), longitude=Decimal("106.69"),
            express_enabled=True,
        )
        product = Product(id=100, shop_id=10, shop=shop)
        cart_item = CartItem(id=1, cart_id=1, product_id=100, product=product, variant=ProductVariant(price=Decimal(100000)), quantity=1)
        cart = Cart(id=1, user_id=1, items=[cart_item])
        db.scalar.return_value = cart

        # Mock road distance provider returning 2.0 km
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal("2.0")))
        monkeypatch.setattr(routes, "_distance_source", lambda: "ROAD")
        monkeypatch.setattr(routes, "_shop_slot_state", lambda *args, **kwargs: (True, 0, 5, None))

        # Mock db returning no active delivery zones
        db.scalars.return_value.all.return_value = []

        res = routes.delivery_quote(
            delivery_type="EXPRESS",
            latitude=Decimal("10.78"),
            longitude=Decimal("106.70"),
            user=user,
            db=db,
        )
        assert not res["eligible"]
        shop_detail = res["shops"][0]
        assert shop_detail["reason"] == "zone_not_configured"
        assert shop_detail["fee"] is None

    def test_outside_radius_fails_closed(self, monkeypatch):
        """When distance exceeds all active zones, quote must fail closed with outside_radius."""
        user = User(id=1, role="CUSTOMER")
        db = MagicMock()
        shop = Shop(
            id=10, name="Shop A",
            latitude=Decimal("10.77"), longitude=Decimal("106.69"),
            express_enabled=True,
        )
        product = Product(id=100, shop_id=10, shop=shop)
        cart_item = CartItem(id=1, cart_id=1, product_id=100, product=product, variant=ProductVariant(price=Decimal(100000)), quantity=1)
        cart = Cart(id=1, user_id=1, items=[cart_item])
        db.scalar.return_value = cart

        # Road distance is 6.0 km
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal("6.0")))
        monkeypatch.setattr(routes, "_distance_source", lambda: "ROAD")
        monkeypatch.setattr(routes, "_shop_slot_state", lambda *args, **kwargs: (True, 0, 5, None))

        # Only one active zone with radius 5.0 km
        active_zone = DeliveryZone(id=1, shop_id=10, zone_name="Inner", radius_km=Decimal("5.0"), is_active=True)
        db.scalars.return_value.all.return_value = [active_zone]

        res = routes.delivery_quote(
            delivery_type="EXPRESS",
            latitude=Decimal("10.78"),
            longitude=Decimal("106.70"),
            user=user,
            db=db,
        )
        assert not res["eligible"]
        shop_detail = res["shops"][0]
        assert shop_detail["reason"] == "outside_radius"
        assert shop_detail["fee"] is None

    def test_matched_zone_includes_metadata_and_unchanged_express_tariff(self, monkeypatch):
        """When inside zone: selects smallest radius, attaches metadata, and calculates express tariff."""
        user = User(id=1, role="CUSTOMER")
        db = MagicMock()
        shop = Shop(
            id=10, name="Shop A",
            latitude=Decimal("10.77"), longitude=Decimal("106.69"),
            express_enabled=True,
        )
        product = Product(id=100, shop_id=10, shop=shop)
        cart_item = CartItem(id=1, cart_id=1, product_id=100, product=product, variant=ProductVariant(price=Decimal(100000)), quantity=1)
        cart = Cart(id=1, user_id=1, items=[cart_item])
        db.scalar.return_value = cart

        # Road distance is 2.3 km (rounds to 2 km)
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal("2.3")))
        monkeypatch.setattr(routes, "_distance_source", lambda: "ROAD")
        monkeypatch.setattr(routes, "_shop_slot_state", lambda *args, **kwargs: (True, 0, 5, None))

        # Two active zones: 3 km and 10 km
        zone_large = DeliveryZone(id=1, shop_id=10, zone_name="Outer", radius_km=Decimal("10.0"), pricing_modifier=Decimal("1.25"), is_active=True)
        zone_small = DeliveryZone(id=2, shop_id=10, zone_name="Inner", radius_km=Decimal("3.0"), pricing_modifier=Decimal("1.10"), is_active=True)
        db.scalars.return_value.all.return_value = [zone_large, zone_small]

        res = routes.delivery_quote(
            delivery_type="EXPRESS",
            latitude=Decimal("10.78"),
            longitude=Decimal("106.70"),
            user=user,
            db=db,
        )
        assert res["eligible"]
        assert res["tariff_status"] == "CONFIGURED"
        shop_detail = res["shops"][0]
        assert shop_detail["eligible"]
        assert shop_detail["zone_name"] == "Inner"
        assert shop_detail["zone_radius_km"] == Decimal("3.0")
        assert shop_detail["pricing_modifier"] == Decimal("1.10")  # Metadata only!
        # Rate for 2 km must be exact EXPRESS rate: 15,000 VND (NOT modified by pricing_modifier!)
        assert shop_detail["fee"] == EXPRESS_FIXED_RATES_VND[2]
        assert res["total_fee"] == EXPRESS_FIXED_RATES_VND[2]
