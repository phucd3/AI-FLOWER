"""Read-only evidence predicates for applied refunds in sales reports."""

from sqlalchemy import and_, case, cast, column, func, literal, or_, select, table, text
from sqlalchemy.dialects.postgresql import JSONB

from app.config import settings
from app.models import FinancialCase


def has_returned_item_units(db):
    """Recognize verified quantity even when the buyer received zero VND."""
    details = FinancialCase.details
    if db.get_bind().dialect.name != "postgresql":
        path = "$.unit_allocation"
        array = case((func.json_type(details, path) == "array", func.json_extract(details, path)), else_="[]")
        entries = func.json_each(array).table_valued("type", "value")
        item = case((entries.c.type == "object", entries.c.value), else_="{}")
        positive_quantity = and_(func.json_type(item, "$.quantity") == "integer",
                                 func.json_extract(item, "$.quantity") > 0)
        return select(1).select_from(entries).where(positive_quantity).exists()

    allocation = cast(details["unit_allocation"], JSONB)
    array = case((func.jsonb_typeof(allocation) == "array", allocation), else_=cast(literal("[]"), JSONB))
    entries = func.jsonb_array_elements(array).table_valued(column("value", JSONB))
    quantity = entries.c.value["quantity"]
    positive_quantity = and_(func.jsonb_typeof(quantity) == "number", quantity.astext.op("~")(r"^[1-9][0-9]*$"))
    unit_allocation = select(1).select_from(entries).where(positive_quantity).exists()
    if (settings.commercial_data_mode == "TEST"
            and db.scalar(text("SELECT to_regclass('public.local_shop_voucher_adjustments') IS NOT NULL"))):
        adjustments = table("local_shop_voucher_adjustments", column("case_id"), schema="public")
        shop_return = select(1).where(adjustments.c.case_id == FinancialCase.id).exists()
        return or_(unit_allocation, shop_return)
    return unit_allocation
