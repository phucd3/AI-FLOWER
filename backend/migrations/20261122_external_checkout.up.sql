-- Run through app.railway_staging migrate-payos, which owns the transaction.

CREATE SEQUENCE public.external_payos_order_code AS bigint START WITH 1000000000000
    MAXVALUE 9007199254740991 NO CYCLE;

CREATE TABLE public.external_payment_attempts (
    id uuid PRIMARY KEY,
    order_id integer NOT NULL REFERENCES public.orders(id),
    provider text NOT NULL CHECK (provider = 'PAYOS'),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    status text NOT NULL CHECK (status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED', 'EXPIRED', 'UNKNOWN')),
    reference varchar(128) NOT NULL CHECK (length(reference) > 0),
    idempotency_key varchar(200) NOT NULL CHECK (length(idempotency_key) > 0),
    provider_request_id varchar(128) NOT NULL CHECK (length(provider_request_id) > 0),
    provider_link_id varchar(128),
    provider_transaction_id varchar(128),
    checkout_url text,
    qr_payload text,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (provider, reference),
    UNIQUE (provider, provider_request_id),
    UNIQUE (order_id, idempotency_key),
    UNIQUE (provider, provider_link_id),
    UNIQUE (provider, provider_transaction_id),
    CHECK ((status = 'PAID') = (provider_transaction_id IS NOT NULL)),
    CHECK (provider <> 'PAYOS' OR (reference ~ '^[1-9][0-9]{0,15}$' AND expires_at IS NOT NULL)),
    CHECK ((checkout_url IS NULL) = (qr_payload IS NULL)),
    CHECK (checkout_url IS NULL OR provider_link_id IS NOT NULL)
);

CREATE UNIQUE INDEX external_payment_single_collectable_order
    ON public.external_payment_attempts (order_id) WHERE status IN ('PENDING', 'UNKNOWN', 'PAID');
CREATE INDEX external_payment_reconciliation
    ON public.external_payment_attempts (updated_at) WHERE status IN ('PENDING', 'UNKNOWN');

CREATE TABLE public.external_payment_receipts (
    provider text NOT NULL CHECK (provider = 'PAYOS'),
    transaction_id varchar(128) NOT NULL CHECK (length(transaction_id) > 0),
    attempt_id uuid NOT NULL REFERENCES public.external_payment_attempts(id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    disposition text NOT NULL CHECK (disposition IN ('APPLIED', 'REVIEW')),
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (provider, transaction_id)
);
CREATE INDEX external_payment_receipts_attempt ON public.external_payment_receipts (attempt_id);
CREATE UNIQUE INDEX external_payment_applied_receipt ON public.external_payment_receipts (attempt_id)
    WHERE disposition = 'APPLIED';

CREATE TABLE public.external_checkout_schema_version (
    version text PRIMARY KEY CHECK (version = '20261122_external_checkout'),
    applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO public.external_checkout_schema_version (version) VALUES ('20261122_external_checkout');

REVOKE ALL ON TABLE public.external_payment_attempts, public.external_payment_receipts,
    public.external_checkout_schema_version FROM PUBLIC, flower_staging_api;
REVOKE ALL ON SEQUENCE public.external_payos_order_code FROM PUBLIC, flower_staging_api;
GRANT SELECT, INSERT ON public.external_payment_attempts, public.external_payment_receipts TO flower_staging_api;
GRANT UPDATE (status, provider_transaction_id, provider_link_id, checkout_url, qr_payload, updated_at)
    ON public.external_payment_attempts TO flower_staging_api;
GRANT SELECT ON public.external_checkout_schema_version TO flower_staging_api;
GRANT USAGE ON SEQUENCE public.external_payos_order_code TO flower_staging_api;
