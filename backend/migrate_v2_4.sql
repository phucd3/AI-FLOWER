CREATE TABLE IF NOT EXISTS inventory_batches (
    id SERIAL PRIMARY KEY,
    variant_id INTEGER NOT NULL REFERENCES product_variants(id) ON DELETE CASCADE,
    batch_code VARCHAR(80) NOT NULL,
    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at DATE NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    available_quantity INTEGER NOT NULL CHECK (available_quantity >= 0),
    wasted_quantity INTEGER NOT NULL DEFAULT 0 CHECK (wasted_quantity >= 0),
    status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    CONSTRAINT uq_inventory_batch_variant_code UNIQUE (variant_id, batch_code)
);
CREATE INDEX IF NOT EXISTS ix_inventory_batches_variant_id ON inventory_batches(variant_id);
CREATE INDEX IF NOT EXISTS ix_inventory_batches_expires_at ON inventory_batches(expires_at);
CREATE INDEX IF NOT EXISTS ix_inventory_batches_status ON inventory_batches(status);
