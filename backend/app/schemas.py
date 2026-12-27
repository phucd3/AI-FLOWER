from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
import re
from typing import Annotated, Literal
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, computed_field, field_serializer, field_validator, model_validator

from app.config import settings
from app.contact_validation import address_text, contact_phone, person_name
from app.services.delivery_service import DeliveryValidationError, VIETNAM_TIME, delivery_window

PersonalName = Annotated[str, BeforeValidator(person_name)]
ContactPhone = Annotated[str, BeforeValidator(contact_phone)]


def _receipt_amount(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Nhập số tiền VND bằng chữ số, tối đa hai chữ số phần lẻ cho chứng từ cũ.")
    return value


ReceiptAmount = Annotated[Decimal, BeforeValidator(_receipt_amount)]
RecordId = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]


def _calendar_value(value, *, date_only=False):
    if value is None or isinstance(value, (date, datetime)):
        return value
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if not date_only:
        pattern += r"(?:[T ].+)?"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Vui lòng nhập ngày hoặc thời điểm theo đúng định dạng.")
    return value


InputDate = Annotated[date, BeforeValidator(lambda value: _calendar_value(value, date_only=True))]
InputDateTime = Annotated[datetime, BeforeValidator(_calendar_value)]


def _voucher_timestamp(value):
    if value is None or isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
        r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})?",
        value,
    ):
        raise ValueError("Nhập ngày và giờ voucher theo định dạng ISO 8601.")
    return value


def _voucher_vietnam_year(value):
    # Check before timezone conversion to avoid underflow or overflow.
    if 1999 <= value.year <= 2101:
        aware = value if value.utcoffset() is not None else value.replace(tzinfo=timezone.utc)
        if 2000 <= aware.astimezone(VIETNAM_TIME).year <= 2100:
            return value
    raise ValueError("Ngày, giờ voucher theo giờ Việt Nam phải từ năm 2000 đến 2100.")


VoucherScheduleDateTime = Annotated[datetime, BeforeValidator(_voucher_timestamp), AfterValidator(_voucher_vietnam_year)]

class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: PersonalName = Field(max_length=120)
    email: EmailStr
    password: str = Field(min_length=6, max_length=72)
    role: Literal["CUSTOMER", "SELLER", "DRIVER"] = "CUSTOMER"
    business_name: str | None = Field(default=None, max_length=150)
    confirm_password: str | None = Field(default=None, max_length=72)
    phone: ContactPhone | None = Field(default=None, max_length=30)
    shop_address: str | None = Field(default=None, max_length=255)
    vehicle_type: str | None = Field(default=None, max_length=40)
    vehicle_number: str | None = Field(default=None, max_length=40)
    service_area: str | None = Field(default=None, max_length=255)
    accept_terms: bool = False
    terms_version: str | None = Field(default=None, max_length=32)
    terms_document_version: str | None = Field(default=None, max_length=32)

    @field_validator("role", mode="before")
    @classmethod
    def normalize_role(cls, role):
        return role.upper() if isinstance(role, str) else role

class LoginIn(BaseModel):
    username: str
    password: str

class ResetPasswordIn(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=6)
    confirm_password: str | None = Field(default=None, max_length=72)

class ProfileUpdateIn(BaseModel):
    full_name: PersonalName = Field(min_length=2, max_length=120)

class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=6)
    new_password: str = Field(min_length=6)
    confirm_password: str | None = Field(default=None, max_length=72)

class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; full_name: str; email: EmailStr; role: str
    approval_required: bool = False

class TokenOut(BaseModel):
    access_token: str; token_type: str = "bearer"

class VariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    shipping_method: str = 'INTERNAL'
    id: int; name: str; price: Decimal; sku: str|None; image_urls: list[str] = Field(default_factory=list); stock_quantity: int; is_active: bool = True
    availability_type: str; minimum_preorder_days: int; preparation_time_days: int; daily_capacity: int|None
    sold_quantity: int | None = Field(default=None, ge=0)
    sold_quantity_status: Literal["VERIFIED", "PARTIAL", "UNAVAILABLE", "NONE"] | None = None

class OptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; name: str; price: Decimal

class ProductReviewStats(BaseModel):
    rating: Decimal | None = None
    review_count: int = 0

    @model_validator(mode="after")
    def require_reviews_for_rating(self):
        if self.review_count == 0:
            self.rating = None
        return self


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class ProductOut(ProductReviewStats):
    model_config = ConfigDict(from_attributes=True)
    id: int; name: str; description: str|None; image_url: str|None = None; image_urls: list[str] = Field(default_factory=list); video_urls: list[str] = Field(default_factory=list); flower_type: str|None; color: str|None; occasion: str|None
    material_type: Literal["FRESH","WAX","DRIED","ARTIFICIAL","GIFT"] | None = None
    base_price: Decimal; shop_id: int; shop_name: str|None = None; shop_city: str|None = None; shop_district: str|None = None; category_id: int|None; status: str = "ACTIVE"
    variants: list[VariantOut] = Field(default_factory=list); options: list[OptionOut] = Field(default_factory=list)
    sold_quantity: int | None = Field(default=None, ge=0)
    sold_quantity_status: Literal["VERIFIED", "PARTIAL", "UNAVAILABLE", "NONE"] | None = None

class SellerVariantOut(VariantOut):
    sellable_stock_quantity: int
    has_batches: bool = False
    costing_managed: bool = False
    reserved_stock_quantity: int | None = None

class SellerProductOut(ProductOut):
    variants: list[SellerVariantOut] = Field(default_factory=list)

class ReviewCreateIn(BaseModel):
    order_id: int
    rating: int = Field(ge=1, le=5)
    comment: str|None = Field(default=None, max_length=2000)

class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; product_id: int; order_id: int; rating: int; comment: str|None
    created_at: datetime; customer_name: str|None = None
    image_ids: list[int] = Field(default_factory=list)

class ProductAICopyIn(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    flower_type: str|None = Field(default=None, max_length=100)
    color: str|None = Field(default=None, max_length=100)
    occasion: str|None = Field(default=None, max_length=100)
    variant_names: list[str] = Field(default_factory=list, max_length=12)

class ProductAICopyOut(BaseModel):
    description: str
    tags: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)
    generation_mode: str = "deterministic_fallback"



class PromoBannerIn(BaseModel):
    id: str = Field(default="", max_length=40)
    title: str = Field(min_length=1, max_length=120)
    subtitle: str|None = Field(default=None, max_length=300)
    image_url: str = Field(default="", max_length=1000)
    link: str|None = Field(default=None, max_length=500)

class ShopOut(BaseModel):
    pickup_confirmation_enabled: bool = False
    pickup_confirmed_at: datetime | None = None
    pickup_locked_until: datetime | None = None
    pickup_revision: str | None = None
    pickup_server_time: datetime | None = None
    routing_verification_source: str|None = None
    location_review_required: bool = False
    model_config = ConfigDict(from_attributes=True)
    id: int; code: str|None = None; seller_id: int; name: str; description: str|None = None; address: str|None = None
    city: str|None = None; district: str|None = None; service_area: str|None = None
    latitude: Decimal|None = None; longitude: Decimal|None = None; location_updated_at: datetime|None = None
    routing_verified: bool = False
    delivery_radius_km: Decimal|None = None; delivery_fee: Decimal|None = None; hourly_delivery_capacity: int = 5
    express_enabled: bool = True; express_radius_km: Decimal|None = None; express_fee: Decimal|None = None; express_capacity: int = 5
    fast_enabled: bool = False; scheduled_enabled: bool = True
    opening_time: str|None = None; closing_time: str|None = None; rating: Decimal = Decimal("5.0"); status: str
    image_url: str|None = None; image_urls: list[str] = Field(default_factory=list)
    tagline: str|None = None; announcement: str|None = None; hero_image_url: str|None = None
    featured_product_ids: list[int] = Field(default_factory=list)
    promo_banners: list[dict] = Field(default_factory=list)

class ShopUpsertIn(BaseModel):
    pickup_address_confirmed: bool = Field(default=False, strict=True, exclude=True)
    @field_validator("name", mode="before")
    @classmethod
    def clean_shop_name(cls, value):
        return value.strip() if settings.commercial_live and isinstance(value, str) else value

    @field_validator("hourly_delivery_capacity", "express_capacity", mode="before")
    @classmethod
    def shop_capacity_integer(cls, value):
        return catalog_integer(value)

    name: str = Field(min_length=2, max_length=150)
    description: str|None = Field(default=None, max_length=3000)
    address: str|None = Field(default=None, max_length=255)
    city: str|None = Field(default=None, max_length=100)
    district: str|None = Field(default=None, max_length=100)
    latitude: Decimal|None = Field(default=None, ge=-90, le=90)
    longitude: Decimal|None = Field(default=None, ge=-180, le=180)
    # Backend-signed evidence from Place/Reverse; never persisted on the row.
    location_verification_token: str|None = Field(default=None, max_length=4096)
    location_verification_confirmed: bool = Field(default=False, exclude=True)
    service_area: str|None = Field(default=None, max_length=255)
    delivery_radius_km: Decimal|None = Field(default=None, ge=0, le=500)
    hourly_delivery_capacity: int = Field(default=5, ge=1, le=500)
    express_enabled: bool = True
    express_radius_km: Decimal|None = Field(default=None, ge=0, le=500)
    express_capacity: int = Field(default=5, ge=1, le=500)
    fast_enabled: bool = False
    scheduled_enabled: bool = True
    opening_time: str|None = Field(default=None, max_length=10)
    closing_time: str|None = Field(default=None, max_length=10)
    # Storefront decoration fields (partial updates only touch provided keys).
    image_url: str|None = Field(default=None, max_length=1000)
    image_urls: list[str] = Field(default_factory=list, max_length=12)
    tagline: str|None = Field(default=None, max_length=200)
    announcement: str|None = Field(default=None, max_length=400)
    hero_image_url: str|None = Field(default=None, max_length=1000)
    featured_product_ids: list[int] = Field(default_factory=list, max_length=10)
    promo_banners: list[PromoBannerIn] = Field(default_factory=list, max_length=6)

class DeliverySlotConfigIn(BaseModel):
    time_slot: str = Field(min_length=11, max_length=11)
    is_active: bool = True
    capacity: int|None = Field(default=None, ge=1, le=500)

    @field_validator("time_slot")
    @classmethod
    def valid_time_slot(cls, value):
        from app.services.delivery_service import normalize_slot
        try:
            return normalize_slot(value)
        except Exception as exc:
            raise ValueError(str(exc)) from exc

class DeliverySlotsConfigIn(BaseModel):
    slots: list[DeliverySlotConfigIn] = Field(min_length=1, max_length=32)

    @field_validator("slots")
    @classmethod
    def unique_slots(cls, values):
        names = [slot.time_slot for slot in values]
        if len(names) != len(set(names)):
            raise ValueError("Không được lặp khung giờ")
        return values

class DeliveryZoneIn(BaseModel):
    zone_name: str = Field(min_length=1, max_length=100)
    radius_km: Decimal = Field(gt=0, le=500)
    is_active: bool = True

class DeliveryZoneUpdateIn(BaseModel):
    zone_name: str | None = Field(default=None, min_length=1, max_length=100)
    radius_km: Decimal | None = Field(default=None, gt=0, le=500)
    is_active: bool | None = None

class DeliveryZoneOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    shop_id: int
    zone_name: str
    radius_km: Decimal
    pricing_modifier: Decimal
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None

class DriverCreateIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: PersonalName = Field(min_length=2, max_length=120)
    phone: ContactPhone = Field(min_length=8, max_length=30)
    vehicle_type: str|None = Field(default=None, max_length=40)
    vehicle_number: str|None = Field(default=None, max_length=40)

class DriverStatusIn(BaseModel):
    status: str
    current_lat: Decimal|None = Field(default=None, ge=-90, le=90)
    current_lng: Decimal|None = Field(default=None, ge=-180, le=180)

    @field_validator("status")
    @classmethod
    def driver_status_ok(cls, value):
        value = value.upper()
        if value not in {"OFFLINE", "AVAILABLE"}:
            raise ValueError("Driver can set status to OFFLINE or AVAILABLE")
        return value

class DriverLocationIn(BaseModel):
    latitude: Decimal = Field(ge=-90, le=90)
    longitude: Decimal = Field(ge=-180, le=180)

class DeliveryOtpIn(BaseModel):
    otp: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")

class DriverMiniOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    full_name: str
    phone: str
    vehicle_type: str|None = None
    vehicle_number: str|None = None
    rating: Decimal
    status: str|None = None
    current_lat: Decimal|None = None
    current_lng: Decimal|None = None

class AdminAssignDriverIn(BaseModel):
    driver_id: RecordId
    reason: str | None = Field(default=None, min_length=5, max_length=300)

class AdminJobStatusIn(BaseModel):
    status: str
    reason: str = Field(min_length=5, max_length=500)
    location_updated_at: datetime|None = None

class FailedDeliveryAttemptIn(BaseModel):
    reason_code: Literal["RECIPIENT_UNAVAILABLE", "ADDRESS_NOT_FOUND", "DELIVERY_REFUSED", "ACCESS_BLOCKED", "OTHER"]
    contact_outcome: Literal["CONTACTED", "NO_ANSWER", "UNREACHABLE"]

class SellerCODCollectionReportIn(BaseModel):
    outcome: Literal["COLLECTED", "NOT_COLLECTED"]
    reason_code: Literal["FULL_AMOUNT_COLLECTED", "RECIPIENT_DID_NOT_PAY", "PARTIAL_AMOUNT", "OTHER"]
    amount: Decimal = Field(ge=0)

class AdminCODCollectionReviewIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    approved: bool
    reason: str = Field(min_length=5, max_length=500)

class AdminFailedReturnRefundIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reason: str = Field(min_length=5, max_length=500)

class DeliveryEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    event_type: str
    from_status: str|None = None
    to_status: str
    created_at: datetime

class DeliveryJobTrackingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    cod: dict|None = None
    id: int
    status: str
    assigned_at: datetime|None = None
    accepted_at: datetime|None = None
    picked_up_at: datetime|None = None
    delivered_at: datetime|None = None
    location_status: str = "LOCATION_UNAVAILABLE"
    driver_location_status: str = "LOCATION_UNAVAILABLE"
    driver: DriverMiniOut|None = None
    events: list[DeliveryEventOut] = Field(default_factory=list)

    @computed_field
    @property
    def attempt(self) -> int:
        return 1 + sum(event.event_type == "DELIVERY_RETRY_STARTED" for event in self.events)

    @model_validator(mode="after")
    def restrict_tracking(self):
        if settings.commercial_live and self.status not in {
            "DRIVER_ASSIGNED", "DRIVER_ACCEPTED", "DRIVER_TO_SHOP", "ARRIVED_AT_SHOP",
            "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "RETURN_PENDING",
        }:
            if self.driver:
                self.driver = self.driver.model_copy(update={"current_lat": None, "current_lng": None, "phone": ""})
            self.driver_location_status = "LOCATION_UNAVAILABLE"
        return self

    @field_serializer("assigned_at", "accepted_at", "picked_up_at", "delivered_at")
    def serialize_tracking_time(self, value):
        if value is None:
            return None
        if settings.commercial_live and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()


# PostgreSQL INTEGER and Numeric(12,2) limits for new catalog writes.
CART_INTEGER_MAX = 2_147_483_647
CATALOG_PRICE_MAX = Decimal("9999999999.99")


def catalog_integer(value):
    if value is not None and (type(value) is not int or not 0 <= value <= CART_INTEGER_MAX):
        raise ValueError("Cần số nguyên không âm trong giới hạn lưu trữ.")
    return value


def catalog_price(value):
    if value > CATALOG_PRICE_MAX or value != value.quantize(Decimal("0.01")):
        raise ValueError("Giá vượt giới hạn lưu trữ hoặc có quá hai chữ số phần lẻ.")
    return value


class CatalogNamedInput(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def reject_catalog_nul(cls, value):
        parts = value if isinstance(value, list) else [value]
        if any(isinstance(part, str) and "\x00" in part for part in parts):
            raise ValueError("Dữ liệu sản phẩm không được chứa ký tự NUL.")
        return value

    @field_validator("price", "base_price", mode="before", check_fields=False)
    @classmethod
    def plain_price(cls, value):
        if type(value) not in {str, int, Decimal} or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", str(value)):
            raise ValueError("Giá cần là số thập phân thông thường, tối đa hai chữ số phần lẻ.")
        return value

    @field_validator("name", mode="before", check_fields=False)
    @classmethod
    def trim_catalog_name(cls, value):
        if isinstance(value, str) and not value.isprintable():
            raise ValueError("Tên sản phẩm, biến thể hoặc phụ kiện không được chứa ký tự ẩn.")
        return value.strip() if isinstance(value, str) else value


class ProductOptionIn(CatalogNamedInput):
    _clean_id = field_validator("id", mode="before")(catalog_integer)
    _valid_price = field_validator("price")(catalog_price)

    id: int|None = None
    name: str = Field(min_length=1, max_length=100)
    price: Decimal = Field(default=Decimal("0"), ge=0)

class ProductVariantIn(CatalogNamedInput):
    @field_validator('shipping_method')
    @classmethod
    def shipping_profile(cls,value):
        if value!='INTERNAL' and not (settings.commercial_live and settings.commercial_data_mode=='TEST'):
            raise ValueError('Phương thức giao qua hãng chưa được mở ngoài Commercial TEST.')
        return value
    _integers = field_validator(
        "id", "stock_quantity", "minimum_preorder_days", "preparation_time_days", "daily_capacity", mode="before"
    )(catalog_integer)
    _valid_price = field_validator("price")(catalog_price)

    @field_validator("sku", mode="before")
    @classmethod
    def clean_sku(cls, value):
        if isinstance(value, str) and not value.isprintable():
            raise ValueError("SKU không được chứa ký tự ẩn.")
        return (value.strip() or None) if settings.commercial_live and isinstance(value, str) else value

    @field_validator("availability_type")
    @classmethod
    def check_availability(cls, value):
        if settings.commercial_live and value not in {"IN_STOCK", "PRE_ORDER", "MADE_TO_ORDER", "SAME_DAY"}:
            raise ValueError("Loại hàng không hợp lệ.")
        return value

    id: int|None = None
    name: str = Field(min_length=1, max_length=100)
    image_urls: list[str] = Field(default_factory=list, max_length=1)
    price: Decimal = Field(gt=0)
    sku: str|None = Field(default=None, max_length=80)
    stock_quantity: int = Field(default=0, ge=0)
    availability_type: str = "IN_STOCK"
    shipping_method: Literal['INTERNAL','EXTERNAL','BOTH'] = 'INTERNAL'
    minimum_preorder_days: int = Field(default=0, ge=0)
    preparation_time_days: int = Field(default=0, ge=0)
    daily_capacity: int|None = Field(default=None, ge=1)

class InventoryBatchIn(BaseModel):
    _quantity = field_validator("quantity", mode="before")(catalog_integer)

    @field_validator("batch_code", mode="before")
    @classmethod
    def clean_batch_code(cls, value):
        return value.strip() if settings.commercial_live and isinstance(value, str) else value

    batch_code: str = Field(min_length=1, max_length=80)
    expires_at: InputDate
    sale_date: InputDate|None = None
    quantity: int = Field(gt=0)
    received_at: InputDateTime|None = None

class InventoryBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; variant_id: int; batch_code: str; received_at: datetime
    sale_date: date|None = None
    expires_at: date; quantity: int; available_quantity: int; wasted_quantity: int; status: str

class ProductCreateIn(CatalogNamedInput):
    _category_id = field_validator("category_id", mode="before")(catalog_integer)
    _valid_base_price = field_validator("base_price")(catalog_price)

    name: str = Field(min_length=2, max_length=180)
    description: str|None = Field(default=None, max_length=5000)
    image_url: str|None = Field(default=None, max_length=1000)
    image_urls: list[str] = Field(default_factory=list, max_length=1)
    video_urls: list[str] = Field(default_factory=list, max_length=3)
    flower_type: str|None = Field(default=None, max_length=100)
    color: str|None = Field(default=None, max_length=100)
    occasion: str|None = Field(default=None, max_length=100)
    base_price: Decimal = Field(gt=0)
    material_type: Literal["FRESH","WAX","DRIED","ARTIFICIAL","GIFT"] | None = None
    category_id: int|None = None
    variants: list[ProductVariantIn] = Field(default_factory=list)
    options: list[ProductOptionIn] = Field(default_factory=list)

class ProductUpdateIn(ProductCreateIn):
    status: str = "ACTIVE"

    @field_validator("status")
    @classmethod
    def check_product_status(cls, value):
        if settings.commercial_live and value not in {"ACTIVE", "INACTIVE"}:
            raise ValueError("Trạng thái sản phẩm không hợp lệ.")
        return value


class DirectStockIn(BaseModel):
    expected_quantity: Annotated[int, Field(strict=True, ge=0, le=CART_INTEGER_MAX)]
    quantity: Annotated[int, Field(strict=True, ge=0, le=CART_INTEGER_MAX)]

CartPositiveInteger = Annotated[int, Field(strict=True, ge=1, le=CART_INTEGER_MAX)]


class CartItemIn(BaseModel):
    product_id: CartPositiveInteger
    variant_id: CartPositiveInteger
    quantity: CartPositiveInteger = 1
    option_ids: list[CartPositiveInteger] = Field(default_factory=list)


class CartItemQuantityIn(BaseModel):
    quantity: CartPositiveInteger


MixedVoucherPlanId = Annotated[str, Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]


class CheckoutIn(BaseModel):
    external_tariffs: dict[Annotated[int,Field(gt=0,le=2147483647)],Annotated[str,Field(pattern='^[0-9a-f]{32}$')]] = Field(default_factory=dict,max_length=100)
    external_dispatch_date: InputDate|None = None
    loyalty_points: int = Field(default=0, strict=True, ge=0, le=9_999_999_999)
    address_id: RecordId | None = None
    recipient_name: str = Field(min_length=2)
    recipient_phone: str = Field(min_length=8, max_length=30)
    shipping_address: str = Field(min_length=5)
    shipping_city: str|None = Field(default=None, max_length=100)
    shipping_district: str|None = Field(default=None, max_length=100)
    latitude: Decimal|None = Field(default=None, ge=-90, le=90)
    longitude: Decimal|None = Field(default=None, ge=-180, le=180)
    requested_delivery_date: InputDate
    requested_time_slot: str = "17:00-18:00"
    payment_method: str = "COD"
    delivery_note: str|None = None
    delivery_type: str = "STANDARD"
    distance_km: Decimal|None = Field(default=None, ge=0, le=500)
    voucher_code: str|None = Field(default=None, max_length=40)
    platform_voucher_code: str | None = Field(default=None, min_length=3, max_length=40)
    delivery_quote_token: str | None = Field(default=None, max_length=1024)
    expected_total: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    # Checkout only these cart lines. None (omitted) keeps the legacy
    # behaviour of buying the whole cart; the unselected lines stay in the
    # cart so shoppers can save items and buy them later.
    cart_item_ids: list[CartPositiveInteger] | None = None
    mixed_shop_id: RecordId | None = None
    mixed_voucher_plan_id: MixedVoucherPlanId | None = None
    shipping_voucher_hold_id: MixedVoucherPlanId | None = None

    @field_validator("payment_method")
    @classmethod
    def payment_method_ok(cls, v):
        v = v.upper()
        if v not in {"COD", "QR_BANKING", "PAYOS", "VNPAY", "MOMO", "WALLET", "DEMO"}: raise ValueError("Unsupported payment method")
        return v

    @field_validator("delivery_type")
    @classmethod
    def delivery_type_ok(cls, v):
        v = v.upper()
        if v not in {"STANDARD", "SCHEDULED", "FAST", "EXPRESS", "EXTERNAL"}: raise ValueError("Unsupported delivery type")
        return v

    @field_validator("requested_time_slot")
    @classmethod
    def slot_ok(cls, v):
        if v=='':return v
        try:
            from app.services.delivery_service import normalize_slot
            return normalize_slot(v)
        except Exception as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode='after')
    def fulfillment_fields(self):
        local_stack = self.delivery_type != "EXTERNAL" and self.payment_method in {"COD", "PAYOS"} and self.shipping_voucher_hold_id
        if self.platform_voucher_code is not None and (
            (self.delivery_type != "EXTERNAL" and not local_stack) or self.mixed_shop_id is None
            or not self.voucher_code or self.mixed_voucher_plan_id or self.loyalty_points
        ):
            raise ValueError("Cần nhóm qua hãng hoặc nội thành đủ điều kiện, voucher cước, mã Shop và voucher sàn. Tổ hợp này chưa hỗ trợ điểm thưởng.")
        if self.shipping_voucher_hold_id and self.mixed_shop_id is None:
            raise ValueError('Chọn nhóm giao cho voucher cước.')
        if self.mixed_voucher_plan_id and (self.mixed_shop_id is None or self.voucher_code is not None):
            raise ValueError('Phiên voucher cần đúng nhóm và không kết hợp mã Shop của nhóm.')
        if self.delivery_type=='EXTERNAL':
            if not self.external_tariffs or not self.external_dispatch_date:raise ValueError('Kiện ngoài cần chọn biểu phí từng shop và ngày bàn giao dự kiến.')
            if self.external_dispatch_date>date.max-timedelta(days=31):raise ValueError('Ngày bàn giao nằm ngoài khoảng thời gian được hỗ trợ.')
            self.requested_time_slot=''
        elif self.external_tariffs or self.external_dispatch_date or not self.requested_time_slot:
            raise ValueError('Thông tin vận chuyển ngoài không áp dụng cho giao nội thành.')
        return self

class VoucherCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=3, max_length=40)
    name: str = Field(min_length=1, max_length=160)
    discount_type: str
    discount_value: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    max_discount: Decimal|None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    min_subtotal: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    starts_at: VoucherScheduleDateTime | None = None
    ends_at: VoucherScheduleDateTime | None = None
    usage_limit: int|None = Field(default=None, strict=True, gt=0, le=2_147_483_647)
    per_customer_limit: int = Field(default=1, strict=True, ge=1, le=2_147_483_647)
    scope: str = "PLATFORM"
    shop_id: int|None = Field(default=None, strict=True, gt=0, le=2_147_483_647)
    is_active: bool = Field(default=True, strict=True)
    budget_vnd: int | None = Field(default=None, strict=True, gt=0, le=999_999_999_999)
    funded_by: Literal["SELLER", "PLATFORM", "CO_FUNDED"] | None = None
    product_ids: list[Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]] = Field(default_factory=list, max_length=100)
    variant_ids: list[Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]] = Field(default_factory=list, max_length=100)
    target_segment: Literal["NEW", "RETURNING", "LOYAL", "VIP", "AT_RISK", "INACTIVE", "POTENTIAL"] | None = None

    allow_partial_discount: bool = Field(default=False, strict=True)

    @field_validator("discount_value", "max_discount", "min_subtotal", mode="before")
    @classmethod
    def voucher_decimal(cls, value):
        # Decimal strings preserve the original notation of fractional percentages.
        if value is None or (
            type(value) in {str, int, Decimal}
            and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", str(value))
        ):
            return value
        raise ValueError("Nhập chữ số. Phần trăm có thể dùng dấu chấm với tối đa hai chữ số phần lẻ.")

    @field_validator("discount_type")
    @classmethod
    def discount_type_ok(cls, v):
        v = v.upper()
        if v not in {"PERCENTAGE", "FIXED"}: raise ValueError("Unsupported discount type")
        return v

    @field_validator("scope")
    @classmethod
    def scope_ok(cls, v):
        v = v.upper()
        if v not in {"PLATFORM", "SHOP"}: raise ValueError("Unsupported voucher scope")
        return v

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value):
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("code", "name", mode="before")
    @classmethod
    def voucher_text(cls, value):
        if isinstance(value, str) and not value.isprintable():
            raise ValueError("Mã và tên voucher không được chứa ký tự điều khiển hoặc ký tự ẩn.")
        return value

    @field_validator("starts_at", "ends_at")
    @classmethod
    def voucher_utc(cls, value):
        if value is None or value.tzinfo is None:
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    @model_validator(mode="after")
    def consistent_terms(self):
        if (self.scope == "SHOP") != (self.shop_id is not None):
            raise ValueError("Phạm vi cửa hàng của voucher không hợp lệ")
        if self.discount_type == "PERCENTAGE" and self.discount_value > 100:
            raise ValueError("Mức giảm phần trăm phải từ trên 0 đến 100")
        vnd_values = (self.max_discount, self.min_subtotal)
        if self.discount_type == "FIXED":
            vnd_values += (self.discount_value,)
        if any(amount is not None and amount.as_tuple().exponent < 0 for amount in vnd_values):
            raise ValueError("Các khoản tiền voucher phải là số nguyên VND.")
        if self.starts_at is not None and self.ends_at is not None and self.starts_at >= self.ends_at:
            raise ValueError("Hạn voucher phải sau thời điểm bắt đầu")
        if self.usage_limit is not None and self.per_customer_limit > self.usage_limit:
            raise ValueError("Lượt dùng cho mỗi khách không được vượt tổng số lượt")
        advanced = (self.budget_vnd is not None or self.product_ids or self.variant_ids
                    or self.target_segment or self.allow_partial_discount)
        if advanced and (self.funded_by is None or self.budget_vnd is None):
            raise ValueError("Voucher có ngân sách hoặc đối tượng phải khai báo nguồn tài trợ và ngân sách")
        if self.funded_by is not None and self.budget_vnd is None:
            raise ValueError("Voucher tài trợ cần ngân sách")
        if self.funded_by in {"SELLER", "CO_FUNDED"} and self.scope != "SHOP":
            raise ValueError("Voucher do Seller tài trợ phải thuộc một cửa hàng")
        if len(set(self.product_ids)) != len(self.product_ids) or len(set(self.variant_ids)) != len(self.variant_ids):
            raise ValueError("Sản phẩm hoặc SKU bị lặp")
        return self

class VoucherOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; code: str; name: str; discount_type: str; discount_value: Decimal
    max_discount: Decimal|None; min_subtotal: Decimal; starts_at: datetime|None; ends_at: datetime|None
    usage_limit: int|None; per_customer_limit: int; used_count: int; scope: str; shop_id: int|None; is_active: bool
    budget_vnd: int | None = None
    funded_by: str | None = None
    product_ids: list[int] = Field(default_factory=list)
    variant_ids: list[int] = Field(default_factory=list)
    target_segment: str | None = None
    allow_partial_discount: bool = False
    can_toggle_academic_activation: bool = False


class VoucherApplyOut(BaseModel):
    code: str; discount_amount: Decimal; subtotal: Decimal; total: Decimal
    delivery_quote: dict

class CustomerAddressFields(BaseModel):
    city: str|None = Field(default=None, max_length=100)
    district: str|None = Field(default=None, max_length=100)
    address: str = Field(min_length=5, max_length=255)
    latitude: Decimal|None = Field(default=None, ge=-90, le=90)
    longitude: Decimal|None = Field(default=None, ge=-180, le=180)
    note: str|None = Field(default=None, max_length=2000)
    is_default: bool = False
    # Backend-signed evidence from Place/Reverse; never persisted on the row.
    location_verification_token: str|None = Field(default=None, max_length=4096)
    location_verification_confirmed: bool = Field(default=False, exclude=True)

class CustomerAddressIn(CustomerAddressFields):
    recipient_name: PersonalName = Field(min_length=2, max_length=120)
    recipient_phone: ContactPhone = Field(min_length=8, max_length=30)

    @model_validator(mode="after")
    def validate_coordinate_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Vui lòng cung cấp đủ vĩ độ và kinh độ hoặc để trống cả hai.")
        return self

    @field_validator("address", "city", "district")
    @classmethod
    def validate_address_part(cls, value, info):
        return address_text(value, required=info.field_name == "address")

    @field_validator("note")
    @classmethod
    def validate_note(cls, value):
        if value and "\x00" in value:
            raise ValueError("Ghi chú không được chứa ký tự NUL.")
        return value

class CustomerAddressOut(CustomerAddressFields):
    routing_verification_source: str|None = None
    location_review_required: bool = False
    model_config = ConfigDict(from_attributes=True)
    recipient_name: str
    recipient_phone: str
    id: int
    created_at: datetime
    updated_at: datetime|None = None
    routing_verified: bool = False

class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; method: str; amount: Decimal; status: str; transaction_code: str|None; payment_reference: str|None = None
    instructions: str|None = None; paid_at: datetime|None
    transaction_type: str | None = None

class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; shop_id: int; shop_name: str|None = None; recipient_name: str; recipient_phone: str; address: str; delivery_date: date
    shipping_city: str|None = None; shipping_district: str|None = None
    recipient_latitude: Decimal|None = None; recipient_longitude: Decimal|None = None
    shop_latitude: Decimal|None = None; shop_longitude: Decimal|None = None
    location_status: str = "LOCATION_UNAVAILABLE"
    eta_is_estimate: bool = True
    time_slot: str; delivery_fee: Decimal; status: str; tracking_code: str|None; note: str|None
    delivery_type: str = "STANDARD"; distance_km: Decimal|None = None; distance_source: str|None = None; eta_min: int|None = None; eta_max: int|None = None
    provider: str|None = None; provider_delivery_id: str|None = None; driver_name: str|None = None
    driver_phone: str|None = None; tracking_url: str|None = None
    job: DeliveryJobTrackingOut|None = None
    dispatch_cutoff: dict | None = None

    @computed_field
    @property
    def requested_window(self) -> dict | None:
        try:
            start, end = delivery_window(self.delivery_date, self.time_slot)
        except DeliveryValidationError:
            return None
        return {"starts_at_utc": start, "ends_at_utc": end, "timezone": "Asia/Ho_Chi_Minh", "type": "REQUESTED"}

class SellerOrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    fulfillment_method: str = 'INTERNAL'
    id: int; seller_id: int; shop_id: int; shop_name: str|None = None; subtotal: Decimal; commission_amount: Decimal; seller_payout: Decimal; status: str
    delivery: DeliveryOut|None = None

class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; seller_id: int; shop_id: int; product_id: int; variant_id: int; product_name: str; variant_name: str
    option_summary: str|None = None; quantity: int; unit_price: Decimal; line_total: Decimal

class OrderVoucherOut(BaseModel):
    scope: Literal["SHOP", "PLATFORM", "SHIPPING"]
    code: str
    discount_vnd: Decimal


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int; order_code: str|None = None; total_amount: Decimal; subtotal: Decimal; discount_amount: Decimal; voucher_code: str|None
    delivery_fee: Decimal; status: str; payment_status: str
    delivery_type: str = "STANDARD"; delivery_distance_km: Decimal|None = None; delivery_distance_source: str|None = None
    delivery_eta_min: int|None = None; delivery_eta_max: int|None = None
    shipping_address: str; recipient_name: str; recipient_phone: str; delivery_note: str|None
    requested_delivery_date: date; requested_time_slot: str; created_at: datetime
    shipping_city: str|None = None; shipping_district: str|None = None
    applied_vouchers: list[OrderVoucherOut] = Field(default_factory=list)
    items: list[OrderItemOut] = Field(default_factory=list); seller_orders: list[SellerOrderOut] = Field(default_factory=list); payment: PaymentOut|None = None


class AIChatMessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation: list[dict] = Field(default_factory=list, max_length=40)
    max_products: int = Field(default=6, ge=1, le=12)

class AISearchIn(AIChatMessageIn):
    address_id: RecordId | None = None

class AIProductCard(ProductReviewStats):
    material_type: Literal["FRESH","WAX","DRIED","ARTIFICIAL","GIFT"] | None = None
    sold_quantity: int | None = Field(default=None,ge=0)
    sold_quantity_status: Literal["VERIFIED", "PARTIAL", "UNAVAILABLE", "NONE"] | None = None
    id: int
    name: str
    shop_id: int
    shop_name: str|None = None
    shop_city: str|None = None
    shop_district: str|None = None
    base_price: Decimal
    image_url: str|None = None
    image_urls: list[str] = Field(default_factory=list)
    description: str|None = None
    flower_type: str|None = None
    color: str|None = None
    occasion: str|None = None
    min_price: Decimal|None = None
    max_price: Decimal|None = None
    stock_quantity: int|None = None
    delivery_available: bool|None = None
    requested_delivery_date: date|None = None
    earliest_delivery_date: date|None = None
    delivery_label: str|None = None
    variants: list[dict] = Field(default_factory=list)
    recommendation_reason: str|None = None
    relevance_score: float|None = None
    eligible_to_order: bool|None = None
    eligibility_reason: str|None = None
    eligibility_status: str|None = None
    eligibility_message: str|None = None
    requested_quantity: int|None = None
    requested_unit: str|None = None
    requested_unit_was_explicit: bool|None = None
    requested_stems_per_bouquet: int|None = None
    selected_variant_id: int|None = None
    selected_variant_name: str|None = None
    selected_variant_order_quantity: int|None = None
    matched_constraints: list[str] = Field(default_factory=list)

class AIComparison(BaseModel):
    product_ids: list[int] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)

class AIShopCard(BaseModel):
    id: int
    seller_id: int
    name: str
    description: str|None = None
    address: str|None = None
    city: str|None = None
    district: str|None = None
    rating: Decimal|None = None

class AIChatOut(BaseModel):
    reply: str
    intent: str
    products: list[AIProductCard] = Field(default_factory=list)
    shops: list[AIShopCard] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    comparison: AIComparison|None = None
    retrieval_mode: str = "deterministic_fallback"
    semantic_enabled: bool = False
    vision_status: str | None = None
    # Domain admission and catalog identity are distinct, never probabilities.
    image_domain_status: Literal["IN_DOMAIN", "OUT_OF_DOMAIN", "AMBIGUOUS"] | None = None
    image_match_status: Literal["EXACT_MATCH", "HIGH_CONFIDENCE_SIMILAR", "NO_MATCH", "AMBIGUOUS"] | None = None
    vision_reason: str | None = None
    vision_attributes: dict | None = None
    vision_provider: str | None = None
    vision_model: str | None = None
    retry_after_seconds: int | None = None
    ai_provider: str | None = None
    ai_model: str | None = None
    visual_similarity: bool = False


class ConversationCreateIn(BaseModel):
    shop_id: int

class MessageCreateIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)

class ProductMessageIn(BaseModel):
    product_id: int
    variant_id: int
    quantity: int = Field(default=1, strict=True, ge=1, le=99)
    option_ids: list[int] = Field(default_factory=list)
    note: str|None = Field(default=None, max_length=500)

class QuoteCreateIn(ProductMessageIn):
    unit_price: Decimal = Field(gt=0, le=Decimal("9999999999.99"), decimal_places=2)

    @field_validator("unit_price", mode="before")
    @classmethod
    def quote_price_format(cls, value):
        if settings.commercial_live and (
            type(value) not in (str, int) or not re.fullmatch(r"[0-9]{1,10}", str(value))
        ):
            raise ValueError("Giá báo phải là số nguyên VND từ 1 đến 9.999.999.999.")
        return value

class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    conversation_id: int
    sender_id: int
    sender_name: str | None = None
    sender_role: str | None = None
    content: str
    message_type: str = "TEXT"
    product_id: int | None = None
    variant_id: int | None = None
    product_name: str | None = None
    variant_name: str | None = None
    product_image: str | None = None
    quantity: int | None = None
    option_ids: list[int] = Field(default_factory=list)
    option_summary: str | None = None
    unit_price: Decimal | None = None
    quote_status: str | None = None
    quote_note: str | None = None
    created_at: datetime
    read_at: datetime | None = None

class ConversationOut(BaseModel):
    id: int
    customer_id: int
    customer_name: str
    shop_id: int
    shop_name: str
    shop_city: str | None = None
    shop_district: str | None = None
    last_message: str | None = None
    last_message_at: datetime | None = None
    unread_count: int = 0


class SellerOrderItemManageOut(BaseModel):
    product_name: str; variant_name: str; quantity: int; unit_price: Decimal; line_total: Decimal; option_summary: str|None = None

class SellerOrderManageOut(BaseModel):
    fulfillment_method: str = "INTERNAL"
    id: int; order_id: int; order_code: str|None = None; shop_id: int; shop_name: str; customer_name: str; customer_phone: str; subtotal: Decimal; commission_amount: Decimal; seller_payout: Decimal; status: str
    requested_delivery_date: date; requested_time_slot: str; shipping_address: str; shipping_city: str|None = None; shipping_district: str|None = None
    delivery: DeliveryOut|None = None
    payment_method: str|None = None
    cod_collection_report: dict|None = None
    payment_status: str|None = None
    settled_revenue: Decimal|None = None
    sla: dict|None = None
    operations: dict | None = None
    created_at: datetime | None = None
    items: list[SellerOrderItemManageOut] = Field(default_factory=list)


class WalletOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    demo_topup_enabled: bool = False
    id: int | None
    user_id: int
    balance: Decimal
    currency: str = "VND"
    is_active: bool = True
    created_at: datetime | None
    updated_at: datetime | None


class WalletTopupIn(BaseModel):
    amount: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2, description="Số tiền nạp (VND)")
    description: str | None = Field(default="Nạp tiền vào ví", max_length=255)
    idempotency_key: str | None = Field(default=None, max_length=120)

    @field_validator("amount", mode="before")
    @classmethod
    def topup_amount_format(cls, value):
        # Plain fractional strings only reach the service's legacy replay check.
        if type(value) not in {str, int, Decimal} or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", str(value)):
            raise ValueError("Nhập số tiền nguyên VND bằng chữ số.")
        return value


class WalletTransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    wallet_id: int
    amount: Decimal
    balance_after: Decimal
    tx_type: str
    reference_id: str | None = None
    idempotency_key: str | None = None
    status: str
    description: str | None = None
    created_at: datetime


class AdminWalletOut(BaseModel):
    id: int
    user_id: int
    user_name: str
    user_email: str
    user_role: str
    balance: Decimal
    currency: str = "VND"
    is_active: bool = True
    created_at: datetime
    updated_at: datetime
