from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, Text, Time, JSON, func, text, UniqueConstraint, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
from app.database import Base


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    PREPARING = "PREPARING"
    READY = "READY"
    DELIVERING = "DELIVERING"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class DeliveryStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    WAITING_FOR_DRIVER = "WAITING_FOR_DRIVER"
    DRIVER_ASSIGNED = "DRIVER_ASSIGNED"
    PICKED_UP = "PICKED_UP"
    PREPARING = "PREPARING"
    READY = "READY"
    DELIVERING = "DELIVERING"
    RETURN_PENDING = "RETURN_PENDING"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


VALID_ORDER_TRANSITIONS = {
    OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED, OrderStatus.FAILED},
    OrderStatus.CONFIRMED: {OrderStatus.PREPARING, OrderStatus.CANCELLED},
    OrderStatus.PREPARING: {OrderStatus.READY, OrderStatus.CANCELLED},
    OrderStatus.READY: {OrderStatus.DELIVERING, OrderStatus.CANCELLED},
    OrderStatus.DELIVERING: {OrderStatus.DELIVERED, OrderStatus.FAILED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
    OrderStatus.FAILED: set(),
}


def can_transition(from_status: OrderStatus | str, to_status: OrderStatus | str) -> bool:
    current = OrderStatus(from_status) if isinstance(from_status, str) else from_status
    target = OrderStatus(to_status) if isinstance(to_status, str) else to_status
    return target in VALID_ORDER_TRANSITIONS.get(current, set())


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    session_version: Mapped[str|None] = mapped_column(String(32), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default="CUSTOMER", index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    email_verified_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    @property
    def approval_required(self) -> bool:
        return self.status == "PENDING_REVIEW"

    seller: Mapped["Seller|None"] = relationship(back_populates="user")
    cart: Mapped["Cart|None"] = relationship(back_populates="user", uselist=False, cascade="all, delete-orphan")
    wishlist_items: Mapped[list["Wishlist"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    addresses: Mapped[list["CustomerAddress"]] = relationship(back_populates="customer", cascade="all, delete-orphan")
    wallet: Mapped["Wallet|None"] = relationship(back_populates="user", uselist=False, cascade="all, delete-orphan")


class CustomerAddress(Base):
    __tablename__ = "customer_addresses"
    __table_args__ = (
        UniqueConstraint("customer_id", "recipient_phone", "address", name="uq_customer_address"),
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="ck_customer_addresses_latitude"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="ck_customer_addresses_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    recipient_name: Mapped[str] = mapped_column(String(120))
    recipient_phone: Mapped[str] = mapped_column(String(30))
    city: Mapped[str|None] = mapped_column(String(100), nullable=True)
    district: Mapped[str|None] = mapped_column(String(100), nullable=True)
    address: Mapped[str] = mapped_column(String(255))
    latitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    longitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    note: Mapped[str|None] = mapped_column(Text(), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    customer: Mapped[User] = relationship(back_populates="addresses")


class RoutingLocationApproval(Base):
    __tablename__ = "routing_location_approvals"

    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    subject_id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    revision: Mapped[str] = mapped_column(String(32))
    approved_by: Mapped[int|None] = mapped_column(ForeignKey("users.id"), nullable=True)
    evidence_reference: Mapped[str] = mapped_column(String(255))
    approved_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    verification_source: Mapped[str] = mapped_column(String(24), default="ADMIN", server_default="ADMIN")
    provider_evidence_hash: Mapped[str|None] = mapped_column(String(64), nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)


class EmailOtp(Base):
    __tablename__ = "email_otps"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    purpose: Mapped[str] = mapped_column(String(30), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class Seller(Base):
    __tablename__ = "sellers"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    business_name: Mapped[str] = mapped_column(String(150))
    verification_status: Mapped[str] = mapped_column(String(20), default="PENDING")
    commission_rate: Mapped[Decimal] = mapped_column(Numeric(5,2), default=5)
    user: Mapped[User] = relationship(back_populates="seller")
    shops: Mapped[list["Shop"]] = relationship(back_populates="seller")

class Shop(Base):
    __tablename__ = "shops"
    __table_args__ = (
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="ck_shops_latitude"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="ck_shops_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str|None] = mapped_column(String(40), unique=True, index=True, nullable=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str|None] = mapped_column(Text())
    image_url: Mapped[str|None] = mapped_column(String(1000), nullable=True)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    address: Mapped[str|None] = mapped_column(String(255))
# Relationships


    city: Mapped[str|None] = mapped_column(String(100), index=True)
    district: Mapped[str|None] = mapped_column(String(100), index=True)
    latitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    longitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    location_updated_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    service_area: Mapped[str|None] = mapped_column(String(255), nullable=True)
    delivery_radius_km: Mapped[Decimal|None] = mapped_column(Numeric(6,2), nullable=True)
    delivery_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), default=30000)
    hourly_delivery_capacity: Mapped[int] = mapped_column(Integer, default=5)
    express_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    express_radius_km: Mapped[Decimal|None] = mapped_column(Numeric(6,2), nullable=True)
    express_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), default=20000, nullable=False)
    express_capacity: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    driver_earning_rate: Mapped[Decimal] = mapped_column(Numeric(5,4), default=Decimal("0.8000"), nullable=False)
    fast_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    scheduled_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    opening_time: Mapped[str|None] = mapped_column(String(10), nullable=True)
    closing_time: Mapped[str|None] = mapped_column(String(10), nullable=True)
    rating: Mapped[Decimal] = mapped_column(Numeric(2,1), default=5.0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    # Storefront decoration: hero banner, slogan, announcement bar, promo
    # banners and the list of pinned/featured products on the shop homepage.
    tagline: Mapped[str|None] = mapped_column(String(200), nullable=True)
    announcement: Mapped[str|None] = mapped_column(String(400), nullable=True)
    hero_image_url: Mapped[str|None] = mapped_column(String(1000), nullable=True)
    featured_product_ids: Mapped[list] = mapped_column(JSON, default=list)
    promo_banners: Mapped[list] = mapped_column(JSON, default=list)
    seller: Mapped[Seller] = relationship(back_populates="shops")
    products: Mapped[list["Product"]] = relationship(back_populates="shop")
    delivery_slots: Mapped[list["DeliverySlot"]] = relationship(back_populates="shop", cascade="all, delete-orphan")
    delivery_zones: Mapped[list["DeliveryZone"]] = relationship(back_populates="shop")


class DeliverySlot(Base):
    __tablename__ = "delivery_slots"
    __table_args__ = (
        UniqueConstraint("shop_id", "time_slot", name="uq_delivery_slots_shop_slot"),
        CheckConstraint("capacity IS NULL OR capacity > 0", name="ck_delivery_slots_capacity_positive"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    time_slot: Mapped[str] = mapped_column(String(40))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    capacity: Mapped[int|None] = mapped_column(Integer, nullable=True)
    shop: Mapped[Shop] = relationship(back_populates="delivery_slots")


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("customer_id", "shop_id", name="uq_conversation_customer_shop"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_message_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    customer: Mapped[User] = relationship()
    shop: Mapped[Shop] = relationship()
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", cascade="all, delete-orphan", order_by="Message.created_at")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    content: Mapped[str] = mapped_column(Text())
    message_type: Mapped[str] = mapped_column(String(20), default="TEXT", index=True)
    product_id: Mapped[int|None] = mapped_column(ForeignKey("products.id"), nullable=True, index=True)
    variant_id: Mapped[int|None] = mapped_column(ForeignKey("product_variants.id"), nullable=True)
    quantity: Mapped[int|None] = mapped_column(Integer, nullable=True)
    option_ids: Mapped[list] = mapped_column(JSON, default=list)
    unit_price: Mapped[Decimal|None] = mapped_column(Numeric(12,2), nullable=True)
    quote_status: Mapped[str|None] = mapped_column(String(20), nullable=True, index=True)
    quote_note: Mapped[str|None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    read_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    product: Mapped["Product|None"] = relationship(foreign_keys=[product_id])
    variant: Mapped["ProductVariant|None"] = relationship(foreign_keys=[variant_id])
    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    sender: Mapped[User] = relationship()

class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str|None] = mapped_column(Text())
    products: Mapped[list["Product"]] = relationship(back_populates="category")

class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    category_id: Mapped[int|None] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str] = mapped_column(String(180), index=True)
    description: Mapped[str|None] = mapped_column(Text())
    material_type: Mapped[str|None] = mapped_column(String(20), nullable=True)
    flower_type: Mapped[str|None] = mapped_column(String(100))
    color: Mapped[str|None] = mapped_column(String(100))
    occasion: Mapped[str|None] = mapped_column(String(100))
    # Added by upgrade_schema() as DB columns (products.image_url / image_urls)
    # but missing from the model — reading them raised AttributeError (500).
    image_url: Mapped[str|None] = mapped_column(String(1000), nullable=True)
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    video_urls: Mapped[list] = mapped_column(JSON, default=list)
    base_price: Mapped[Decimal] = mapped_column(Numeric(12,2))
    rating: Mapped[Decimal|None] = mapped_column(Numeric(2,1), nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    shop: Mapped[Shop] = relationship(back_populates="products")
    category: Mapped[Category|None] = relationship(back_populates="products")
    variants: Mapped[list["ProductVariant"]] = relationship(back_populates="product", cascade="all, delete-orphan")
    options: Mapped[list["ProductOption"]] = relationship(back_populates="product", cascade="all, delete-orphan")


class Wishlist(Base):
    __tablename__ = "wishlists"
    __table_args__ = (UniqueConstraint("user_id", "product_id", name="uq_wishlist_user_product"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    user: Mapped[User] = relationship(back_populates="wishlist_items")
    product: Mapped[Product] = relationship()

class ProductVariant(Base):
    __tablename__ = "product_variants"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    image_urls: Mapped[list] = mapped_column(JSON, default=list)
    price: Mapped[Decimal] = mapped_column(Numeric(12,2))
    sku: Mapped[str|None] = mapped_column(String(80), unique=True)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    availability_type: Mapped[str] = mapped_column(String(20), default="IN_STOCK")
    shipping_method: Mapped[str] = mapped_column(String(20),default='INTERNAL',server_default='INTERNAL')
    minimum_preorder_days: Mapped[int] = mapped_column(Integer, default=0)
    preparation_time_days: Mapped[int] = mapped_column(Integer, default=0)
    daily_capacity: Mapped[int|None] = mapped_column(Integer, nullable=True)
    product: Mapped[Product] = relationship(back_populates="variants")
    inventory_batches: Mapped[list["InventoryBatch"]] = relationship(
        back_populates="variant", cascade="all, delete-orphan"
    )


class InventoryBatch(Base):
    __tablename__ = "inventory_batches"
    __table_args__ = (
        UniqueConstraint("variant_id", "batch_code", name="uq_inventory_batch_variant_code"),
        CheckConstraint("sale_date IS NULL OR sale_date <= expires_at", name="ck_inventory_batch_sale_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    batch_code: Mapped[str] = mapped_column(String(80))
    received_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sale_date: Mapped[date|None] = mapped_column(Date, nullable=True)
    expires_at: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    available_quantity: Mapped[int] = mapped_column(Integer)
    wasted_quantity: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    variant: Mapped[ProductVariant] = relationship(back_populates="inventory_batches")

class ProductOption(Base):
    __tablename__ = "product_options"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    price: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    product: Mapped[Product] = relationship(back_populates="options")

class AvailabilityCalendar(Base):
    __tablename__ = "availability_calendar"
    __table_args__ = (
        UniqueConstraint('variant_id','available_date',name='uq_availability_variant_day'),
        CheckConstraint('capacity >= 0 AND reserved_quantity >= 0 AND reserved_quantity <= capacity',name='ck_availability_capacity'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    available_date: Mapped[date] = mapped_column(Date, index=True)
    sale_mode: Mapped[str|None] = mapped_column(String(20), nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, default=0)
    reserved_quantity: Mapped[int] = mapped_column(Integer, default=0)
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False)

class Cart(Base):
    __tablename__ = "carts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    user: Mapped[User] = relationship(back_populates="cart")
    items: Mapped[list["CartItem"]] = relationship(back_populates="cart", cascade="all, delete-orphan")

class CartItem(Base):
    __tablename__ = "cart_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    option_ids: Mapped[list] = mapped_column(JSON, default=list)
    custom_unit_price: Mapped[Decimal|None] = mapped_column(Numeric(12,2), nullable=True)
    cart: Mapped[Cart] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()
    variant: Mapped[ProductVariant] = relationship()


class CheckoutRequest(Base):
    """Persist a customer's idempotency key with its committed checkout order."""
    __tablename__ = "checkout_requests"
    __table_args__ = (
        UniqueConstraint("customer_id", "idempotency_key", name="uq_checkout_request_customer_key"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class DeliveryQuoteRedemption(Base):
    """A signed quote is consumed in the same transaction as its order."""

    __tablename__ = "delivery_quote_redemptions"
    quote_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), unique=True)


class Voucher(Base):
    __tablename__ = "vouchers"
    __table_args__ = (
        UniqueConstraint("code", name="uq_vouchers_code"),
        CheckConstraint("discount_type IN ('PERCENTAGE','FIXED')", name="ck_voucher_discount_type"),
        CheckConstraint("scope IN ('PLATFORM','SHOP')", name="ck_voucher_scope"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(160))
    discount_type: Mapped[str] = mapped_column(String(20))
    discount_value: Mapped[Decimal] = mapped_column(Numeric(12,2))
    max_discount: Mapped[Decimal|None] = mapped_column(Numeric(12,2), nullable=True)
    min_subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    starts_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    ends_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    usage_limit: Mapped[int|None] = mapped_column(Integer, nullable=True)
    per_customer_limit: Mapped[int] = mapped_column(Integer, default=1)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    scope: Mapped[str] = mapped_column(String(20), default="PLATFORM")
    shop_id: Mapped[int|None] = mapped_column(ForeignKey("shops.id"), nullable=True, index=True)
    seller_id: Mapped[int|None] = mapped_column(ForeignKey("sellers.id"), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class VoucherRedemption(Base):
    __tablename__ = "voucher_redemptions"
    __table_args__ = (UniqueConstraint("voucher_id", "customer_id", "order_id", name="uq_voucher_redemption_order"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("vouchers.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, index=True)
    code: Mapped[str] = mapped_column(String(40))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12,2))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("shipping_latitude IS NULL OR shipping_latitude BETWEEN -90 AND 90", name="ck_orders_shipping_latitude"),
        CheckConstraint("shipping_longitude IS NULL OR shipping_longitude BETWEEN -180 AND 180", name="ck_orders_shipping_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_code: Mapped[str|None] = mapped_column(String(50), unique=True, index=True, nullable=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12,2))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    voucher_code: Mapped[str|None] = mapped_column(String(40), nullable=True)
    delivery_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    delivery_type: Mapped[str] = mapped_column(String(20), default="STANDARD")
    delivery_distance_km: Mapped[Decimal|None] = mapped_column(Numeric(8,2), nullable=True)
    delivery_distance_source: Mapped[str|None] = mapped_column(String(20), nullable=True)
    delivery_eta_min: Mapped[int|None] = mapped_column(Integer, nullable=True)
    confirmed_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True, index=True)
    delivery_eta_max: Mapped[int|None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="PENDING_PAYMENT")
    payment_status: Mapped[str] = mapped_column(String(20), default="UNPAID")
    shipping_address: Mapped[str] = mapped_column(String(255))
    recipient_name: Mapped[str] = mapped_column(String(120))
    recipient_phone: Mapped[str] = mapped_column(String(30))
    delivery_note: Mapped[str|None] = mapped_column(Text())
    shipping_city: Mapped[str|None] = mapped_column(String(100), nullable=True, index=True)
    shipping_district: Mapped[str|None] = mapped_column(String(100), nullable=True, index=True)
    shipping_latitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    shipping_longitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    requested_delivery_date: Mapped[date] = mapped_column(Date, index=True)
    requested_time_slot: Mapped[str] = mapped_column(String(40), default="17:00-18:00")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    seller_orders: Mapped[list["SellerOrder"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    payment: Mapped["Payment|None"] = relationship(back_populates="order", uselist=False, cascade="all, delete-orphan")

class SellerOrder(Base):
    __tablename__ = "seller_orders"
    __table_args__ = (UniqueConstraint("order_id", "shop_id", name="uq_seller_orders_order_shop"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), index=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", name="fk_seller_orders_shop_id_shops"), index=True)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2))
    commission_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    seller_payout: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    status: Mapped[str] = mapped_column(String(30), default="CONFIRMED")
    fulfillment_method: Mapped[str] = mapped_column(String(20),default='INTERNAL',server_default='INTERNAL')
    operations_policy: Mapped[str|None] = mapped_column(String(40), nullable=True)
    operations_activated_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    confirmation_due_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    seller_confirmed_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    preparation_due_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    prepared_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    seller_confirmed_by: Mapped[int|None] = mapped_column(ForeignKey('users.id'), nullable=True)
    prepared_by: Mapped[int|None] = mapped_column(ForeignKey('users.id'), nullable=True)
    order: Mapped[Order] = relationship(back_populates="seller_orders")
    shop: Mapped[Shop] = relationship()
    delivery: Mapped["Delivery|None"] = relationship(back_populates="seller_order", uselist=False, cascade="all, delete-orphan")

    @property
    def shop_name(self) -> str | None:
        return self.shop.name if self.shop else None

class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), index=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", name="fk_order_items_shop_id_shops"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"))
    product_name: Mapped[str] = mapped_column(String(180))
    variant_name: Mapped[str] = mapped_column(String(100), default="")
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12,2))
    line_total: Mapped[Decimal] = mapped_column(Numeric(12,2))
    option_summary: Mapped[str|None] = mapped_column(Text(), nullable=True)
    inventory_reservation: Mapped[dict|None] = mapped_column(JSON(none_as_null=True), nullable=True)
    order: Mapped[Order] = relationship(back_populates="items")

class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("customer_id", "product_id", "order_id", name="uq_review_customer_product_order"),
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_review_rating"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str|None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    customer: Mapped[User] = relationship()
    product: Mapped[Product] = relationship()
    order: Mapped[Order] = relationship()
    images: Mapped[list["ReviewImage"]] = relationship(cascade="all, delete-orphan", order_by="ReviewImage.id")

    @property
    def image_ids(self) -> list[int]:
        return [image.id for image in self.images]


class ReviewImage(Base):
    __tablename__ = "review_images"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"), index=True)
    media_type: Mapped[str] = mapped_column(String(16))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)

class ReviewEvent(Base):
    __tablename__ = "review_events"
    __table_args__ = (
        CheckConstraint("state IN ('ACTIVE', 'HIDDEN', 'DISABLED', 'RESTORED', 'DELETED')", name="ck_review_event_state"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id", ondelete="RESTRICT"), index=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_h: Mapped[datetime|None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str|None] = mapped_column(String(500), nullable=True)
    changes: Mapped[dict] = mapped_column(JSON, nullable=False)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, index=True)
    method: Mapped[str] = mapped_column(String(30), default="COD")
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    transaction_code: Mapped[str|None] = mapped_column(String(100), unique=True, nullable=True)
    paid_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    order: Mapped[Order] = relationship(back_populates="payment")

    @property
    def payment_reference(self) -> str|None:
        return self.transaction_code

    @property
    def transaction_type(self) -> str | None:
        return "DEMO" if self.method == "DEMO" else None

    @property
    def instructions(self) -> str|None:
        if self.method == "COD":
            return "Thanh toán tiền mặt cho nhân viên giao hàng khi nhận hoa."
        if self.method in {"QR_BANKING", "VNPAY", "MOMO"} and self.status == "PENDING":
            return "Giao dịch đang chờ đối soát. Liên hệ hỗ trợ nếu bạn đã chuyển tiền."
        return None

class Delivery(Base):
    __tablename__ = "deliveries"

    @property
    def dispatch_cutoff(self) -> dict | None:
        from app.services.dispatch_cutoff import projected_state

        return projected_state(self)
    __table_args__ = (
        CheckConstraint("recipient_latitude IS NULL OR recipient_latitude BETWEEN -90 AND 90", name="ck_deliveries_recipient_latitude"),
        CheckConstraint("recipient_longitude IS NULL OR recipient_longitude BETWEEN -180 AND 180", name="ck_deliveries_recipient_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    seller_order_id: Mapped[int] = mapped_column(ForeignKey("seller_orders.id"), unique=True, index=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", name="fk_deliveries_shop_id_shops"), index=True)
    recipient_name: Mapped[str] = mapped_column(String(120))
    recipient_phone: Mapped[str] = mapped_column(String(30))
    address: Mapped[str] = mapped_column(String(255))
    delivery_date: Mapped[date] = mapped_column(Date, index=True)
    time_slot: Mapped[str] = mapped_column(String(40))
    delivery_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), default=0)
    delivery_type: Mapped[str] = mapped_column(String(20), default="STANDARD")
    distance_km: Mapped[Decimal|None] = mapped_column(Numeric(8,2), nullable=True)
    distance_source: Mapped[str|None] = mapped_column(String(20), nullable=True)
    eta_min: Mapped[int|None] = mapped_column(Integer, nullable=True)
    eta_max: Mapped[int|None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="SCHEDULED")
    tracking_code: Mapped[str|None] = mapped_column(String(80), unique=True, nullable=True)
    note: Mapped[str|None] = mapped_column(Text())
    shipping_city: Mapped[str|None] = mapped_column(String(100), nullable=True)
    shipping_district: Mapped[str|None] = mapped_column(String(100), nullable=True)
    recipient_latitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    recipient_longitude: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    provider: Mapped[str|None] = mapped_column(String(40), nullable=True)
    provider_delivery_id: Mapped[str|None] = mapped_column(String(120), nullable=True, unique=True)
    driver_name: Mapped[str|None] = mapped_column(String(120), nullable=True)
    driver_phone: Mapped[str|None] = mapped_column(String(30), nullable=True)
    tracking_url: Mapped[str|None] = mapped_column(String(1000), nullable=True)
    last_webhook_id: Mapped[str|None] = mapped_column(String(160), nullable=True, unique=True)
    sla_started_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True, index=True)
    sla_deadline_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True, index=True)
    sla_delivered_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    sla_breached: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    seller_order: Mapped[SellerOrder] = relationship(back_populates="delivery")
    shop: Mapped[Shop] = relationship()
    job: Mapped["DeliveryJob|None"] = relationship(back_populates="delivery", uselist=False, cascade="all, delete-orphan")

    @property
    def location_status(self) -> str:
        lat, lon = self.pickup_coordinates
        return ("AVAILABLE" if None not in (self.recipient_latitude, self.recipient_longitude, lat, lon)
                else "LOCATION_UNAVAILABLE")

    @property
    def pickup_coordinates(self):
        from app.services.seller_pickup import pickup_coordinates

        return pickup_coordinates(self)

    @property
    def shop_latitude(self):
        return self.pickup_coordinates[0]

    @property
    def shop_longitude(self):
        return self.pickup_coordinates[1]

    @property
    def shop_name(self) -> str | None:
        return self.shop.name if self.shop else None


DRIVER_STATUSES = {"OFFLINE", "AVAILABLE", "BUSY", "SUSPENDED"}
DELIVERY_JOB_STATUSES = {
    "CREATED", "SEARCHING_DRIVER", "DRIVER_ASSIGNED", "DRIVER_ACCEPTED", "DRIVER_TO_SHOP",
    "ARRIVED_AT_SHOP", "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "DELIVERED",
    "RETURN_PENDING", "CANCELLED", "FAILED", "EXPIRED",
}

class DeliveryZone(Base):
    __tablename__ = "delivery_zones"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"),
        nullable=False,
    )
    zone_name: Mapped[str] = mapped_column(String(100), nullable=False)
    radius_km: Mapped[Decimal] = mapped_column(
        Numeric(6,2), nullable=False
    )
    pricing_modifier: Mapped[Decimal] = mapped_column(
        Numeric(5,2), nullable=False, default=1.00
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    
    # Constraints
    __table_args__ = (
        UniqueConstraint("shop_id", "zone_name", name="uq_delivery_zones_shop_zone"),
        CheckConstraint("radius_km > 0", name="ck_delivery_zones_radius_positive"),
        CheckConstraint("pricing_modifier > 0", name="ck_delivery_zones_modifier_positive"),
    )
    
    # Relationship
    shop: Mapped["Shop"] = relationship(back_populates="delivery_zones")

class DriverProfile(Base):
    __tablename__ = "driver_profiles"
    __table_args__ = (
        CheckConstraint("status IN ('OFFLINE','AVAILABLE','BUSY','SUSPENDED')", name="ck_driver_profiles_status"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="ck_driver_profiles_rating"),
        CheckConstraint("total_deliveries >= 0 AND total_earnings >= 0", name="ck_driver_profiles_totals"),
        CheckConstraint("current_lat IS NULL OR current_lat BETWEEN -90 AND 90", name="ck_driver_profiles_latitude"),
        CheckConstraint("current_lng IS NULL OR current_lng BETWEEN -180 AND 180", name="ck_driver_profiles_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    vehicle_type: Mapped[str|None] = mapped_column(String(40), nullable=True)
    vehicle_number: Mapped[str|None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="OFFLINE", nullable=False, index=True)
    current_lat: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    current_lng: Mapped[Decimal|None] = mapped_column(Numeric(10,7), nullable=True)
    rating: Mapped[Decimal] = mapped_column(Numeric(3,2), default=Decimal("5.00"), nullable=False)
    total_deliveries: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_earnings: Mapped[Decimal] = mapped_column(Numeric(12,2), default=Decimal("0"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    location_updated_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    user: Mapped[User] = relationship()
    jobs: Mapped[list["DeliveryJob"]] = relationship(back_populates="driver")
    locations: Mapped[list["DriverLocation"]] = relationship(back_populates="driver", cascade="all, delete-orphan")


class DriverLocation(Base):
    __tablename__ = "driver_locations"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_driver_locations_latitude"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_driver_locations_longitude"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("driver_profiles.id", ondelete="CASCADE"), index=True)
    latitude: Mapped[Decimal] = mapped_column(Numeric(10,7), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(10,7), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    driver: Mapped[DriverProfile] = relationship(back_populates="locations")


class GrabWebhookEvent(Base):
    __tablename__ = "grab_webhook_events"
    event_key: Mapped[str] = mapped_column(String(170), primary_key=True)
    booking_id: Mapped[str] = mapped_column(String(120))
    delivery_id: Mapped[int|None] = mapped_column(ForeignKey("deliveries.id", ondelete="SET NULL"), index=True)
    payload_digest: Mapped[str|None] = mapped_column(String(64), nullable=True)
    disposition: Mapped[str] = mapped_column(String(40))


class GrabWebhookObservation(Base):
    __tablename__ = "grab_webhook_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_key: Mapped[str] = mapped_column(ForeignKey("grab_webhook_events.event_key"), index=True)
    booking_id: Mapped[str] = mapped_column(String(120))
    delivery_id: Mapped[int|None] = mapped_column(ForeignKey("deliveries.id", ondelete="SET NULL"), index=True)
    provider_status: Mapped[str] = mapped_column(String(40))
    payload_digest: Mapped[str] = mapped_column(String(64))
    disposition: Mapped[str] = mapped_column(String(40))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeliveryJob(Base):
    __tablename__ = "delivery_jobs"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_delivery_jobs_delivery"),
        CheckConstraint("status IN ('CREATED','SEARCHING_DRIVER','DRIVER_ASSIGNED','DRIVER_ACCEPTED','DRIVER_TO_SHOP','ARRIVED_AT_SHOP','PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','RETURN_PENDING','DELIVERED','CANCELLED','FAILED','EXPIRED')", name="ck_delivery_jobs_status"),
        CheckConstraint("otp_attempts >= 0 AND otp_attempts <= 5", name="ck_delivery_jobs_otp_attempts"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), unique=True, index=True)
    driver_id: Mapped[int|None] = mapped_column(ForeignKey("driver_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="CREATED", nullable=False, index=True)
    assigned_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    accepted_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    picked_up_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    route_eta_minutes: Mapped[int|None] = mapped_column(Integer, nullable=True)
    route_eta_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    rejected_driver_ids: Mapped[list] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=list, server_default=text("'[]'"), nullable=False)
    otp_hash: Mapped[str|None] = mapped_column(String(64), nullable=True)
    otp_expires_at: Mapped[datetime|None] = mapped_column(DateTime, nullable=True)
    otp_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    delivery: Mapped[Delivery] = relationship(back_populates="job")
    driver: Mapped[DriverProfile|None] = relationship(back_populates="jobs")
    events: Mapped[list["DeliveryEvent"]] = relationship(back_populates="job", cascade="all, delete-orphan", order_by="DeliveryEvent.created_at")
    earning: Mapped["DriverEarning|None"] = relationship(back_populates="job", uselist=False, cascade="all, delete-orphan")
    photos: Mapped[list["DeliveryPhoto"]] = relationship(back_populates="job", cascade="all, delete-orphan", order_by="DeliveryPhoto.uploaded_at")

    @property
    def location_status(self) -> str:
        delivery = self.delivery
        return delivery.location_status if delivery else "LOCATION_UNAVAILABLE"

    @property
    def driver_location_status(self) -> str:
        driver = self.driver
        return ("AVAILABLE" if driver and driver.current_lat is not None and driver.current_lng is not None
                else "LOCATION_UNAVAILABLE")


ALLOWED_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MIN_DELIVERY_PHOTOS = 2
MAX_DELIVERY_PHOTO_SIZE_MB = 10


class DispatchRouteClaim(Base):
    __tablename__ = "dispatch_route_claims"

    job_id: Mapped[int] = mapped_column(ForeignKey("delivery_jobs.id", ondelete="CASCADE"), primary_key=True)
    retry_after: Mapped[datetime] = mapped_column(DateTime)


class DeliveryPhoto(Base):
    """Proof-of-delivery photo uploaded by the driver."""
    __tablename__ = "delivery_photos"
    __table_args__ = (
        CheckConstraint("file_size_bytes > 0", name="ck_delivery_photos_size_positive"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_job_id: Mapped[int] = mapped_column(ForeignKey("delivery_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("driver_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    job: Mapped["DeliveryJob"] = relationship(back_populates="photos")
    driver: Mapped["DriverProfile"] = relationship()


class DeliveryEvent(Base):
    __tablename__ = "delivery_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), index=True)
    delivery_job_id: Mapped[int] = mapped_column(ForeignKey("delivery_jobs.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    from_status: Mapped[str|None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    actor_user_id: Mapped[int|None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    job: Mapped[DeliveryJob] = relationship(back_populates="events")
    actor: Mapped[User|None] = relationship()


class DriverEarning(Base):
    __tablename__ = "driver_earnings"
    __table_args__ = (UniqueConstraint("delivery_job_id", name="uq_driver_earnings_job"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_job_id: Mapped[int] = mapped_column(ForeignKey("delivery_jobs.id", ondelete="CASCADE"), index=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("driver_profiles.id"), index=True)
    delivery_fee: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    driver_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    platform_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    job: Mapped[DeliveryJob] = relationship(back_populates="earning")
    driver: Mapped[DriverProfile] = relationship()


class Wallet(Base):
    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint("balance >= 0", name="ck_wallets_balance_non_negative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), server_default=text("0.00"), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="VND", server_default=text("'VND'"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    user: Mapped[User] = relationship(back_populates="wallet")
    transactions: Mapped[list["WalletTransaction"]] = relationship(
        back_populates="wallet", cascade="all, delete-orphan", order_by="desc(WalletTransaction.created_at)"
    )


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id", ondelete="CASCADE"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    tx_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)  # TOPUP, PAYMENT, REFUND
    reference_id: Mapped[str|None] = mapped_column(String(100), nullable=True, index=True)
    idempotency_key: Mapped[str|None] = mapped_column(String(120), unique=True, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="COMPLETED", server_default=text("'COMPLETED'"), nullable=False)
    description: Mapped[str|None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    wallet: Mapped[Wallet] = relationship(back_populates="transactions")


class SellerBankAccount(Base):
    """Immutable beneficiary details. Validation metadata may change."""

    __tablename__ = "seller_bank_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), index=True)
    bank_code: Mapped[str] = mapped_column(String(20))
    last_four: Mapped[str] = mapped_column(String(4))
    encrypted_details: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class SellerSettlement(Base):
    """One reconciled allocation per delivered parcel."""

    __tablename__ = "seller_settlements"
    seller_order_id: Mapped[int] = mapped_column(ForeignKey("seller_orders.id"), primary_key=True)
    goods: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    commission: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    shipping_charge: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    shipping_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    seller_net: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    credit: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    custody: Mapped[str] = mapped_column(String(12))
    evidence_ref: Mapped[str] = mapped_column(String(100), unique=True)
    ledger_id: Mapped[int | None] = mapped_column(ForeignKey("wallet_transactions.id"), unique=True)
    reviewed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class SellerWithdrawal(Base):
    __tablename__ = "seller_withdrawals"
    __table_args__ = (
        UniqueConstraint("wallet_id", "request_key", name="uq_seller_withdrawal_request"),
        CheckConstraint("amount > 0", name="ck_seller_withdrawal_positive"),
        CheckConstraint("status IN ('PENDING','APPROVED','PROCESSING','PAID','REJECTED','FAILED')",
                        name="ck_seller_withdrawal_status"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), index=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("seller_bank_accounts.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    request_key: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12), index=True)
    processing_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    payout_reference: Mapped[str | None] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    bank_account: Mapped[SellerBankAccount] = relationship()


class SellerFinanceEvent(Base):
    """Append-only review history for settlements, bank verification and withdrawals."""

    __tablename__ = "seller_finance_events"
    __table_args__ = (UniqueConstraint("subject_type", "subject_id", "action", name="uq_seller_finance_action"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    subject_type: Mapped[str] = mapped_column(String(12), index=True)
    subject_id: Mapped[str] = mapped_column(String(32), index=True)
    action: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str | None] = mapped_column(String(40))
    evidence_ref: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


SELLER_FINANCE_TABLES = {
    SellerBankAccount.__tablename__, SellerSettlement.__tablename__,
    SellerWithdrawal.__tablename__, SellerFinanceEvent.__tablename__,
}


class ShopDeliveryClosure(Base):
    __tablename__ = "shop_delivery_closures"
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)


class DeliveryAppointment(Base):
    __tablename__ = "delivery_appointments"
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="ck_delivery_appointment_window"),)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


DELIVERY_CALENDAR_TABLES = {ShopDeliveryClosure.__tablename__, DeliveryAppointment.__tablename__}


class VariantShippingProfile(Base):
    __tablename__ = "variant_shipping_profiles"
    __table_args__ = (CheckConstraint("mass_g > 0 AND length_mm > 0 AND width_mm > 0 AND height_mm > 0",
                                      name="ck_variant_shipping_positive"),)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id", ondelete="CASCADE"), primary_key=True)
    mass_g: Mapped[int] = mapped_column(Integer)
    length_mm: Mapped[int] = mapped_column(Integer)
    width_mm: Mapped[int] = mapped_column(Integer)
    height_mm: Mapped[int] = mapped_column(Integer)


class DeliveryPackingSnapshot(Base):
    __tablename__ = "delivery_packing_snapshots"
    delivery_id: Mapped[int] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), primary_key=True)
    details: Mapped[dict] = mapped_column(JSON)


PARCEL_PRICING_TABLES = {VariantShippingProfile.__tablename__, DeliveryPackingSnapshot.__tablename__}


class FinancialCase(Base):
    __tablename__ = "financial_cases"
    __table_args__ = (
        CheckConstraint("kind IN ('SHIPPING','REFUND','REFUND_DEBT','COMMISSION_DEBT')", name="ck_financial_case_kind"),
        CheckConstraint("status IN ('PENDING','APPLIED','REJECTED')", name="ck_financial_case_status"),
        UniqueConstraint("kind", "parcel_id", "request_key", name="uq_financial_case_request"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    parcel_id: Mapped[int] = mapped_column(ForeignKey("seller_orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(12), index=True)
    request_key: Mapped[str] = mapped_column(String(80))
    submitted_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reason_code: Mapped[str] = mapped_column(String(40))
    evidence_ref: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON)
    movement_ref: Mapped[str | None] = mapped_column(String(100), unique=True)
    outcome: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class SellerObligationEntry(Base):
    """Positive assessments and negative independently evidenced recoveries or reductions."""

    __tablename__ = "seller_obligation_entries"
    __table_args__ = (
        CheckConstraint("kind IN ('REFUND','COMMISSION') AND amount <> 0", name="ck_seller_obligation_entry"),
        UniqueConstraint("source_ref", "kind", name="uq_seller_obligation_source"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    parcel_id: Mapped[int] = mapped_column(ForeignKey("seller_orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    source_ref: Mapped[str] = mapped_column(String(80))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


FINANCIAL_RECONCILIATION_TABLES = {FinancialCase.__tablename__, SellerObligationEntry.__tablename__}
