-- Checkout idempotency records. Apply only through the approved database
-- migration process after reviewing the target and taking the required backup.
CREATE TABLE IF NOT EXISTS checkout_requests (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(id),
    idempotency_key VARCHAR(200) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),
    CONSTRAINT uq_checkout_request_customer_key UNIQUE (customer_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_checkout_requests_customer_id ON checkout_requests(customer_id);
CREATE UNIQUE INDEX IF NOT EXISTS ix_checkout_requests_order_id ON checkout_requests(order_id);
