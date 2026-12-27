"""Shared immutable tariff projection and integer parcel arithmetic."""
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import func, select
from app.services.admin_accounts_service import fingerprint
from app.services.parcel_pricing import stacked_geometry,volumetric_grams
from app.services.delivery_tariff_service import DeliveryTariffError

def utc(value):return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

def tariff_clock(db):
    if db.bind.dialect.name == 'postgresql':
        return utc(db.scalar(select(func.clock_timestamp())))
    return datetime.now(timezone.utc)

def tariff_view(row,retired=None):
    fields=('id','shop_id','carrier','service','region_version','origin_code','destination_code','included_g','step_g',
        'max_billable_g','divisor','max_length_mm','max_width_mm','max_height_mm','base_fee_vnd','step_fee_vnd','eta_min_days','eta_max_days','reason')
    result={key:getattr(row,key) for key in fields}
    result.update({key:utc(getattr(row,key)).isoformat() for key in ('starts_at','ends_at','created_at')})
    result['retired_at']=utc(retired.retired_at).isoformat() if retired else None
    result['revision']=fingerprint(result)
    return result

def calculate(row,items,profiles):
    try:geometry=stacked_geometry(items,profiles)
    except DeliveryTariffError as error:raise HTTPException(409,str(error)) from None
    if any(geometry[key]>getattr(row,'max_'+key) for key in ('length_mm','width_mm','height_mm')):
        raise HTTPException(409,'Kích thước kiện vượt giới hạn đã cấu hình cho hãng/dịch vụ.')
    volumetric=volumetric_grams(geometry,row.divisor);billable=max(geometry['mass_g'],volumetric)
    if billable>row.max_billable_g:raise HTTPException(409,'Khối lượng tính cước vượt giới hạn của biểu phí.')
    steps=(max(0,billable-row.included_g)+row.step_g-1)//row.step_g
    fee=row.base_fee_vnd+steps*row.step_fee_vnd
    if fee>100000000:raise HTTPException(409,'Phí kiện vượt phạm vi báo giá.')
    packing={str(item.variant_id):{key:getattr(profiles[item.variant_id],key) for key in ('mass_g','length_mm','width_mm','height_mm')} for item in items}
    return dict(geometry_version='STACK_V1',geometry=geometry,profiles=packing,items=[dict(variant_id=item.variant_id,quantity=item.quantity) for item in items],
        volumetric_g=volumetric,billable_g=billable,extra_steps=steps,fee_vnd=fee)
