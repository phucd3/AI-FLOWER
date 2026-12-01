from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas import CustomerAddressIn, CustomerAddressOut, DriverCreateIn, ProfileUpdateIn, RegisterIn


@pytest.mark.parametrize("name", ["   ", "Nguyễn 123", "Lan 🌹", "Lan\tAnh", "Lan\u200bAnh", "  -- ", "Anh''Mai", "A" * 121, 234])
def test_invalid_person_name_is_rejected_on_writes(name):
    with pytest.raises(ValidationError):
        ProfileUpdateIn(full_name=name)
    with pytest.raises(ValidationError):
        RegisterIn(email="test@example.org", password="Fixture-only2026!", full_name=name)
    with pytest.raises(ValidationError):
        CustomerAddressIn(recipient_name=name, recipient_phone="0912345678", address="1 Fixture Road")


@pytest.mark.parametrize("phone", ["abcd5678", "12345678", "09012345678", "+8491234", "+0123456789",
                                   "09123\t45678", "09123🌹45678", "٠٩١٢٣٤٥٦٧٨", 912345678])
def test_invalid_phone_is_rejected_on_writes(phone):
    with pytest.raises(ValidationError):
        DriverCreateIn(full_name="Nguyễn An", email="test@example.org", password="Fixture-only2026!", phone=phone)
    with pytest.raises(ValidationError):
        CustomerAddressIn(recipient_name="Nguyễn An", recipient_phone=phone, address="1 Fixture Road")


@pytest.mark.parametrize(("name", "normalized"), [
    ("  Nguye\u0302\u0303n\u00a0 An  ", "Nguyễn An"),
    ("Anne-Marie O’Connor", "Anne-Marie O’Connor"),
    ("李 小龍", "李 小龍"),
    ("أحمد حَسَن", "أحمد حَسَن"),
])
def test_names_support_unicode_letters_and_internal_separators(name, normalized):
    assert ProfileUpdateIn(full_name=name).full_name == normalized


@pytest.mark.parametrize(("phone", "normalized"), [
    ("+84 912-345-678", "0912345678"), ("024 1234 5678", "02412345678"),
    ("+1 415-555-0100", "+14155550100"),
])
def test_phone_normalization(phone, normalized):
    row = CustomerAddressIn(recipient_name="Nguyễn An", recipient_phone=phone, address="1 Fixture Road")
    assert row.recipient_phone == normalized


def test_address_read_keeps_historical_values():
    row = CustomerAddressOut(id=1, recipient_name="Legacy 123", recipient_phone="letters1",
                             address="1 Fixture Road", created_at=date(2026, 11, 30))
    assert (row.recipient_name, row.recipient_phone) == ("Legacy 123", "letters1")
