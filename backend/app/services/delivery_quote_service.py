"""Road tariff composition and short-lived checkout quote verification."""

import hashlib
import hmac
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import TYPE_CHECKING
from uuid import uuid4

import jwt

if TYPE_CHECKING:
    from app.models import CartItem

from app.services.delivery_tariff_service import DeliveryFeeQuote, quote_delivery_fee
from app.services.road_distance_service import RoadDistanceProvider, get_road_distance_km


def quote_delivery_fee_from_route(
    tariff_type: str,
    origin_latitude: Decimal | None,
    origin_longitude: Decimal | None,
    destination_latitude: Decimal | None,
    destination_longitude: Decimal | None,
    *,
    provider: RoadDistanceProvider | None = None,
) -> DeliveryFeeQuote:
    """Compose backend coordinates -> road distance -> existing calculator.

    This helper is not wired into HTTP quote or checkout routes. Distances
    rounding to zero remain unavailable.
    """
    normalized = tariff_type.strip().upper() if isinstance(tariff_type, str) else ""
    if normalized not in {"STANDARD", "EXPRESS"}:
        return quote_delivery_fee(normalized, None)
    distance_km = get_road_distance_km(
        origin_latitude,
        origin_longitude,
        destination_latitude,
        destination_longitude,
        provider=provider,
    )
    return quote_delivery_fee(normalized, distance_km)



QUOTE_TTL = timedelta(minutes=5)


def snapshot_distance_km(distance: Decimal) -> Decimal:
    """Use the same distance precision in quotes and persisted delivery snapshots."""
    return distance.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def delivery_quote_digest(
    customer_id: int,
    address_id: int | None,
    destination: tuple[Decimal | None, Decimal | None],
    delivery_type: str,
    delivery_date: date,
    slot: str,
    cart_items: list["CartItem"],
    parcel_fees: dict[int, Decimal],
    *,
    location_revisions: tuple[str, ...] = (),
    parcel_distances: dict[int, Decimal] | None = None,
    subtotal: Decimal | None = None,
    voucher_code: str | None = None,
    discount: Decimal | None = None,
    packing: dict[int, dict] | None = None,
    line_amounts: dict[int, Decimal] | None = None,
    voucher_line_ids: set[int] | None = None,
    voucher_funding_id: int | None = None,
    loyalty_policy_id: int | None = None,
    loyalty_points: int = 0,
    loyalty_rate: int = 0,
    mixed_shop_id: int | None = None,
    mixed_voucher_plan_id: str | None = None,
    local_voucher_terms: dict | None = None,
) -> str:
    def coordinate(value: Decimal | None) -> str | None:
        return str(value.normalize()) if value is not None else None

    items = sorted(
        (item.id, item.product_id, item.variant_id, item.quantity, sorted(item.option_ids or []),
         item.product.shop.id, coordinate(item.product.shop.latitude), coordinate(item.product.shop.longitude))
        for item in cart_items
    )
    binding = [
        customer_id, address_id, [coordinate(value) for value in destination], delivery_type,
        delivery_date.isoformat(), slot, items, location_revisions,
        sorted((shop_id, str(Decimal(fee).normalize())) for shop_id, fee in parcel_fees.items()),
        sorted((shop_id, coordinate(snapshot_distance_km(distance)))
               for shop_id, distance in (parcel_distances or {}).items()),
        coordinate(subtotal), voucher_code, coordinate(discount),
    ]
    if packing:
        binding.append(sorted(packing.items()))
    if line_amounts is not None:
        binding.append(sorted((item_id, coordinate(amount)) for item_id, amount in line_amounts.items()))
    if voucher_line_ids:
        binding.append(sorted(voucher_line_ids))
    if voucher_funding_id is not None:
        binding.append(["voucher_funding", voucher_funding_id])
    if loyalty_policy_id is not None:
        binding.append(["loyalty_policy", loyalty_policy_id])
    if loyalty_points:
        binding.append(["loyalty_redemption", loyalty_points, loyalty_rate])
    if mixed_shop_id is not None:
        binding.append(["mixed_shop", mixed_shop_id])
    if mixed_voucher_plan_id is not None:
        binding.append(["mixed_voucher_plan", mixed_voucher_plan_id])
    if local_voucher_terms:
        binding.append(["local_voucher_terms", local_voucher_terms])
    return hashlib.sha256(json.dumps(binding, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _quote_signing_key(secret: str) -> bytes:
    return hmac.digest(secret.encode(), b"ai-flower/delivery-quote/v1", "sha256")


def issue_delivery_quote(digest: str, secret: str, *, quote_id: str | None = None,
                         expires_at: datetime | None = None) -> str:
    return jwt.encode(
        {"digest": digest, "exp": expires_at or datetime.now(timezone.utc) + QUOTE_TTL, "jti": quote_id or uuid4().hex},
        _quote_signing_key(secret),
        algorithm="HS256",
    )


def verified_delivery_quote_id(token: str | None, digest: str, secret: str) -> str | None:
    verified = verified_delivery_quote(token, digest, secret)
    return verified[0] if verified else None


def verified_delivery_quote(token: str | None, digest: str, secret: str) -> tuple[str, datetime] | None:
    if not token:
        return None
    try:
        claims = jwt.decode(
            token, _quote_signing_key(secret), algorithms=["HS256"],
            options={"require": ["exp", "digest", "jti"]},
        )
    except jwt.InvalidTokenError:
        return None
    signed_digest = claims["digest"]
    if isinstance(signed_digest, str) and hmac.compare_digest(signed_digest, digest):
        try:
            return claims["jti"], datetime.fromtimestamp(int(claims["exp"]), timezone.utc)
        except (ValueError, TypeError, OverflowError, OSError):
            return None
    return None
