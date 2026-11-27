-- Additive migration for the approved PostgreSQL migration pipeline.
BEGIN;

CREATE TABLE IF NOT EXISTS routing_location_approvals (
    kind VARCHAR(20) NOT NULL,
    subject_id INTEGER NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    revision VARCHAR(32) NOT NULL,
    approved_by INTEGER NOT NULL REFERENCES users(id),
    evidence_reference VARCHAR(255) NOT NULL,
    approved_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, subject_id)
);

CREATE TABLE IF NOT EXISTS delivery_quote_redemptions (
    quote_id VARCHAR(32) PRIMARY KEY,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE
);

COMMIT;
