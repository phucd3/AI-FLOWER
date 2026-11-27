-- v0.4 schema additions for a fresh database are created by SQLAlchemy.
-- If upgrading an existing v0.3 database, run equivalent ALTER TABLE statements
-- generated for your PostgreSQL instance before restarting the API.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS recipient_name VARCHAR(120) NOT NULL DEFAULT 'Customer';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS recipient_phone VARCHAR(30) NOT NULL DEFAULT '';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_note TEXT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS requested_time_slot VARCHAR(40) NOT NULL DEFAULT '17:00-19:00';
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS variant_name VARCHAR(100) NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS payments (id SERIAL PRIMARY KEY, order_id INTEGER UNIQUE NOT NULL REFERENCES orders(id), method VARCHAR(30) NOT NULL DEFAULT 'COD', amount NUMERIC(12,2) NOT NULL, status VARCHAR(20) NOT NULL DEFAULT 'PENDING', transaction_code VARCHAR(100) UNIQUE, paid_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS deliveries (id SERIAL PRIMARY KEY, seller_order_id INTEGER UNIQUE NOT NULL REFERENCES seller_orders(id), recipient_name VARCHAR(120) NOT NULL, recipient_phone VARCHAR(30) NOT NULL, address VARCHAR(255) NOT NULL, delivery_date DATE NOT NULL, time_slot VARCHAR(40) NOT NULL, delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0, status VARCHAR(30) NOT NULL DEFAULT 'SCHEDULED', tracking_code VARCHAR(80) UNIQUE, note TEXT);
ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS option_ids JSONB NOT NULL DEFAULT '[]';
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS option_summary TEXT;
