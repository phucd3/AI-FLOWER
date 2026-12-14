"""Apply the optional, versioned one-parcel motorcycle packing tariff."""

from sqlalchemy import select

from app.config import ParcelPricing
from app.models import VariantShippingProfile
from app.services.delivery_tariff_service import DeliveryTariffError


def stacked_geometry(items, profiles):
    """Stack packaged units by height within one shop's parcel."""
    if not items or any(item.variant_id not in profiles for item in items):
        raise DeliveryTariffError("PACKING_PROFILE_REQUIRED", "Thiếu khối lượng hoặc kích thước đóng gói của sản phẩm")
    units = [(profiles[item.variant_id], item.quantity) for item in items]
    length = max(unit.length_mm for unit, _ in units)
    width = max(unit.width_mm for unit, _ in units)
    height = sum(unit.height_mm * count for unit, count in units)
    mass = sum(unit.mass_g * count for unit, count in units)
    if any(type(value) is not int or value<=0 for value in (length,width,height,mass)) or any(
            type(item.quantity) is not int or item.quantity<=0 for item in items):
        raise DeliveryTariffError("PACKING_PROFILE_INVALID", "Thông tin đóng gói hoặc số lượng không hợp lệ")
    return {"length_mm":length,"width_mm":width,"height_mm":height,"mass_g":mass}


def volumetric_grams(geometry, divisor):
    """mm³ / (cm³/kg) yields grams, rounded up without binary floats."""
    if type(divisor) is not int or divisor<=0:raise ValueError('Invalid volumetric divisor')
    return (geometry['length_mm']*geometry['width_mm']*geometry['height_mm']+divisor-1)//divisor


def parcel_metrics(pricing: ParcelPricing, tariff, items, profiles):
    geometry=stacked_geometry(items,profiles)
    length,width,height,mass=(geometry[key] for key in ('length_mm','width_mm','height_mm','mass_g'))
    if (mass > pricing.max_mass_g or length > pricing.max_length_mm
            or width > pricing.max_width_mm or height > pricing.max_height_mm):
        raise DeliveryTariffError("PARCEL_OUTSIDE_LIMITS", "Kiện hàng vượt giới hạn giao; hãy giảm số lượng hoặc chia đơn")
    volumetric_mass = volumetric_grams(geometry,pricing.volumetric_mm3_per_gram)
    billable = max(mass, volumetric_mass)
    excess = max(0, billable - pricing.included_grams)
    steps = (excess + pricing.step_grams - 1) // pricing.step_grams
    unit_surcharge = pricing.standard_step_fee_vnd if tariff == "STANDARD" else pricing.express_step_fee_vnd
    fee = steps * unit_surcharge
    if fee > 100_000_000:
        raise DeliveryTariffError("PARCEL_OUTSIDE_LIMITS", "Phụ phí kiện hàng nằm ngoài phạm vi báo giá")
    return {"version": pricing.version, "length_mm": length, "width_mm": width, "height_mm": height,
            "mass_g": mass, "billable_g": billable, "parcel_surcharge_vnd": fee}


def shipping_profiles(db, items):
    variant_ids = {item.variant_id for item in items if item.variant_id is not None}
    return {row.variant_id: row for row in db.scalars(select(VariantShippingProfile).where(
        VariantShippingProfile.variant_id.in_(variant_ids)).execution_options(populate_existing=True))}
