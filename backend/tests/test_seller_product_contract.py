import pytest
from pydantic import ValidationError

from app.schemas import ProductCreateIn, ProductUpdateIn, ProductVariantIn


def test_product_variant_rejects_negative_stock_and_zero_price():
    with pytest.raises(ValidationError):
        ProductVariantIn(name="Bó 10 bông", price=0, stock_quantity=1)
    with pytest.raises(ValidationError):
        ProductVariantIn(name="Bó 10 bông", price=100000, stock_quantity=-1)


def test_product_create_requires_name_and_positive_base_price():
    with pytest.raises(ValidationError):
        ProductCreateIn(name="", base_price=100000)
    with pytest.raises(ValidationError):
        ProductCreateIn(name="Hoa demo", base_price=0)


def test_product_update_preserves_explicit_display_status():
    payload = ProductUpdateIn(name="Hoa demo", base_price=100000, status="INACTIVE")
    assert payload.status == "INACTIVE"
