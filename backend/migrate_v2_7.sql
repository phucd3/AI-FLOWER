CREATE TABLE IF NOT EXISTS customer_addresses (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_name VARCHAR(120) NOT NULL,
    recipient_phone VARCHAR(30) NOT NULL,
    city VARCHAR(100),
    district VARCHAR(100),
    address VARCHAR(255) NOT NULL,
    note TEXT,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_customer_address UNIQUE (customer_id, recipient_phone, address)
);
CREATE INDEX IF NOT EXISTS ix_customer_addresses_customer_id ON customer_addresses(customer_id);
