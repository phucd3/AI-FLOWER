-- migrate_v4_2_wallets.sql
-- PostgreSQL migration for customer wallet balances and audit transaction ledgers.
-- Part of AI FLOWER Project Completion: Wallet and Demo Payment Integration.
-- Idempotent: safe to run multiple times (CREATE TABLE IF NOT EXISTS, ON CONFLICT DO NOTHING).
-- DO NOT EXECUTE DIRECTLY ON PRODUCTION OR SPRINT 02 DEV DB WITHOUT PO APPROVAL.

BEGIN;

-- ============================================================
-- 1. Create wallets table
--    Stores customer wallet balances and active status
-- ============================================================
CREATE TABLE IF NOT EXISTS wallets (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    balance NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    currency VARCHAR(10) NOT NULL DEFAULT 'VND',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),

    -- Constraints
    CONSTRAINT ck_wallets_balance_non_negative CHECK (balance >= 0)
);

CREATE INDEX IF NOT EXISTS ix_wallets_user_id ON wallets(user_id);
CREATE INDEX IF NOT EXISTS ix_wallets_is_active ON wallets(is_active);

-- ============================================================
-- 2. Create wallet_transactions table
--    Audit trail for wallet funding, order payments, and cancellation refunds
-- ============================================================
CREATE TABLE IF NOT EXISTS wallet_transactions (
    id SERIAL PRIMARY KEY,
    wallet_id INTEGER NOT NULL REFERENCES wallets(id) ON DELETE CASCADE,
    amount NUMERIC(14,2) NOT NULL,
    balance_after NUMERIC(14,2) NOT NULL,
    tx_type VARCHAR(30) NOT NULL,
    reference_id VARCHAR(100),
    idempotency_key VARCHAR(120) UNIQUE,
    status VARCHAR(20) NOT NULL DEFAULT 'COMPLETED',
    description VARCHAR(255),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT now(),

    -- Constraints
    CONSTRAINT ck_wallet_transactions_type CHECK (tx_type IN ('TOPUP', 'PAYMENT', 'REFUND', 'WITHDRAW')),
    CONSTRAINT ck_wallet_transactions_status CHECK (status IN ('COMPLETED', 'PENDING', 'FAILED', 'CANCELLED'))
);

CREATE INDEX IF NOT EXISTS ix_wallet_transactions_wallet_id ON wallet_transactions(wallet_id);
CREATE INDEX IF NOT EXISTS ix_wallet_transactions_tx_type ON wallet_transactions(tx_type);
CREATE INDEX IF NOT EXISTS ix_wallet_transactions_reference_id ON wallet_transactions(reference_id);
CREATE INDEX IF NOT EXISTS ix_wallet_transactions_idempotency_key ON wallet_transactions(idempotency_key);
CREATE INDEX IF NOT EXISTS ix_wallet_transactions_created_at ON wallet_transactions(created_at DESC);

-- ============================================================
-- 3. Initialize zero-balance wallets for existing customer accounts
-- ============================================================
INSERT INTO wallets (user_id, balance, currency, is_active)
SELECT u.id, 0.00, 'VND', TRUE
FROM users u
WHERE u.role = 'CUSTOMER'
  AND NOT EXISTS (SELECT 1 FROM wallets w WHERE w.user_id = u.id)
ON CONFLICT (user_id) DO NOTHING;

COMMIT;
