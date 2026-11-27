ALTER TABLE orders ADD COLUMN IF NOT EXISTS subtotal NUMERIC(12,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS discount_amount NUMERIC(12,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS voucher_code VARCHAR(40);
CREATE TABLE IF NOT EXISTS vouchers (
    id SERIAL PRIMARY KEY, code VARCHAR(40) NOT NULL UNIQUE, name VARCHAR(160) NOT NULL,
    discount_type VARCHAR(20) NOT NULL, discount_value NUMERIC(12,2) NOT NULL,
    max_discount NUMERIC(12,2), min_subtotal NUMERIC(12,2) NOT NULL DEFAULT 0,
    starts_at TIMESTAMP NULL, ends_at TIMESTAMP NULL, usage_limit INTEGER NULL,
    per_customer_limit INTEGER NOT NULL DEFAULT 1, used_count INTEGER NOT NULL DEFAULT 0,
    scope VARCHAR(20) NOT NULL DEFAULT 'PLATFORM', shop_id INTEGER NULL REFERENCES shops(id),
    seller_id INTEGER NULL REFERENCES sellers(id), is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS voucher_redemptions (
    id SERIAL PRIMARY KEY, voucher_id INTEGER NOT NULL REFERENCES vouchers(id),
    customer_id INTEGER NOT NULL REFERENCES users(id), order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
    code VARCHAR(40) NOT NULL, discount_amount NUMERIC(12,2) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_voucher_redemption_order UNIQUE (voucher_id, customer_id, order_id)
);
