"""Stable lookup codes and display-only VietQR data for payOS collections."""
from binascii import crc_hqx
import re

from app.services.payment_providers import PaymentProtocolError


# The deployed shared sequence starts here. This offset is part of the public
# code format and must never change, even if the sequence configuration changes.
REFERENCE_START = 1_000_000_000_000
DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
CODE_WIDTH = 6
REFERENCE_END = REFERENCE_START + len(DIGITS) ** CODE_WIDTH
ORDER_PREFIX = "AFD"
WALLET_PREFIX = {"CUSTOMER": "AFV", "SELLER": "AFS"}
PREFIXES = {ORDER_PREFIX, *WALLET_PREFIX.values()}


class PaymentDescriptionRangeError(PaymentProtocolError):
    pass


def payment_description(reference, prefix: str) -> str:
    value = str(reference)
    if prefix not in PREFIXES or not re.fullmatch(r"[1-9][0-9]{0,15}", value):
        raise PaymentDescriptionRangeError("Invalid payOS transaction code source")
    offset = int(value) - REFERENCE_START
    if not 0 <= offset < REFERENCE_END - REFERENCE_START:
        raise PaymentDescriptionRangeError("payOS transaction code range exhausted or unsupported")
    digits = []
    for _ in range(CODE_WIDTH):
        offset, digit = divmod(offset, len(DIGITS))
        digits.append(DIGITS[digit])
    return prefix + "".join(reversed(digits))


def reference_from_code(code: str) -> int | None:
    if not re.fullmatch(r"(?:AFD|AFV|AFS)[0-9A-Z]{6}", code):
        return None
    return REFERENCE_START + int(code[3:], 36)


def _tlv(payload: bytes) -> dict[bytes, bytes]:
    fields = {}
    while payload:
        if len(payload) < 4 or not payload[:4].isdigit():
            raise ValueError("Malformed VietQR field")
        tag, length = payload[:2], int(payload[2:4])
        if tag in fields or not length or len(payload) < length + 4:
            raise ValueError("Duplicate or truncated VietQR field")
        fields[tag], payload = payload[4:4 + length], payload[4 + length:]
    return fields


def qr_fields(payload: str | None) -> tuple[str | None, str | None]:
    """Return only the purpose and a numeric beneficiary account from an intact QR."""
    if not isinstance(payload, str) or not 8 <= len(payload) <= 4096:
        return None, None
    try:
        wire = payload.encode("utf-8")
        if not re.fullmatch(rb"6304[0-9A-Fa-f]{4}", wire[-8:]):
            return None, None
        if int(wire[-4:], 16) != crc_hqx(wire[:-4], 0xFFFF):
            return None, None
        root = _tlv(wire)
        if root.get(b"00") != b"01":
            return None, None
        purpose = _tlv(root.get(b"62", b"")).get(b"08")
        merchant = _tlv(root.get(b"38", b""))
        account = (_tlv(merchant.get(b"01", b"")).get(b"01")
                   if merchant.get(b"00") == b"A000000727" else None)
        description = purpose.decode("utf-8") if purpose else None
    except (UnicodeError, ValueError):
        return None, None
    if description and (len(description) > 64 or not description.isprintable()):
        description = None
    return description, account.decode("ascii") if account and re.fullmatch(rb"[0-9]{4,34}", account) else None


def payment_lookup_fields(reference, prefix: str, qr_payload: str | None) -> dict:
    try:
        code = payment_description(reference, prefix)
    except PaymentDescriptionRangeError:
        code = None  # Unchanged legacy references remain reconcilable.
    description, _ = qr_fields(qr_payload)
    return {"transaction_code": code, "transfer_description": description}
