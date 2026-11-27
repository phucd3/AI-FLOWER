-- For an existing PostgreSQL database created from v0.2.
ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS availability_type VARCHAR(20) NOT NULL DEFAULT 'IN_STOCK';
ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS minimum_preorder_days INTEGER NOT NULL DEFAULT 0;
ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS preparation_time_days INTEGER NOT NULL DEFAULT 0;
ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS daily_capacity INTEGER;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS requested_delivery_date DATE;
CREATE TABLE IF NOT EXISTS availability_calendar (
    id SERIAL PRIMARY KEY,
    variant_id INTEGER NOT NULL REFERENCES product_variants(id),
    available_date DATE NOT NULL,
    capacity INTEGER NOT NULL DEFAULT 0,
    reserved_quantity INTEGER NOT NULL DEFAULT 0,
    is_closed BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS ix_availability_calendar_variant_id ON availability_calendar(variant_id);
CREATE INDEX IF NOT EXISTS ix_availability_calendar_available_date ON availability_calendar(available_date);
CREATE INDEX IF NOT EXISTS ix_orders_requested_delivery_date ON orders(requested_delivery_date);
