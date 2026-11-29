-- Commercial database only. The migration runner owns the transaction.
CREATE TABLE IF NOT EXISTS public.customer_wallet_fundings (
    id uuid PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id),
    idempotency_key uuid NOT NULL,
    provider text NOT NULL CHECK (provider = 'PAYOS'),
    reference bigint NOT NULL UNIQUE,
    amount_vnd integer NOT NULL CHECK (amount_vnd BETWEEN 10000 AND 1000000),
    status text NOT NULL CHECK (status IN ('UNKNOWN', 'PENDING', 'PAID', 'FAILED', 'CANCELLED', 'EXPIRED', 'REVIEW')),
    provider_link_id varchar(128) UNIQUE,
    qr_payload text,
    ledger_id integer UNIQUE REFERENCES public.wallet_transactions(id),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (customer_id, idempotency_key),
    CHECK ((status = 'PAID') = (ledger_id IS NOT NULL)),
    CHECK (qr_payload IS NULL OR provider_link_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_customer_wallet_fundings_recent
    ON public.customer_wallet_fundings (customer_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_wallet_funding_open
    ON public.customer_wallet_fundings (customer_id) WHERE status IN ('UNKNOWN', 'PENDING', 'REVIEW');

ALTER TABLE public.external_payment_receipts
    ADD COLUMN IF NOT EXISTS wallet_funding_id uuid REFERENCES public.customer_wallet_fundings(id);
ALTER TABLE public.external_payment_receipts ALTER COLUMN attempt_id DROP NOT NULL;
DO $wallet_funding$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conrelid = 'public.external_payment_receipts'::regclass
           AND conname = 'ck_external_receipt_one_source'
    ) THEN
        ALTER TABLE public.external_payment_receipts ADD CONSTRAINT ck_external_receipt_one_source
            CHECK ((attempt_id IS NULL) <> (wallet_funding_id IS NULL));
    END IF;
END
$wallet_funding$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_wallet_funding_applied_receipt
    ON public.external_payment_receipts (wallet_funding_id) WHERE disposition = 'APPLIED';

REVOKE ALL ON public.customer_wallet_fundings FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.customer_wallet_fundings TO flower_commercial_api;
GRANT UPDATE (status, provider_link_id, qr_payload, ledger_id, updated_at)
    ON public.customer_wallet_fundings TO flower_commercial_api;
