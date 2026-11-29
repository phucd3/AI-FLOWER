CREATE TABLE IF NOT EXISTS public.driver_wallet_credits (
    earning_id integer PRIMARY KEY REFERENCES public.driver_earnings(id),
    driver_id integer NOT NULL REFERENCES public.driver_profiles(id),
    amount numeric(14,2) NOT NULL CHECK (amount > 0),
    payment_method text NOT NULL CHECK (payment_method IN ('PAYOS', 'WALLET')),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX IF NOT EXISTS ix_driver_wallet_credits_owner ON public.driver_wallet_credits (driver_id);

CREATE TABLE IF NOT EXISTS public.driver_bank_accounts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    driver_id integer NOT NULL REFERENCES public.driver_profiles(id),
    bank_code varchar(20) NOT NULL,
    last_four char(4) NOT NULL CHECK (last_four ~ '^[0-9]{4}$'),
    encrypted_details bytea NOT NULL,
    verified_at timestamp,
    verified_by integer REFERENCES public.users(id),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CHECK ((verified_at IS NULL) = (verified_by IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_driver_bank_accounts_owner ON public.driver_bank_accounts (driver_id);

CREATE TABLE IF NOT EXISTS public.driver_withdrawals (
    id varchar(32) PRIMARY KEY,
    driver_id integer NOT NULL REFERENCES public.driver_profiles(id),
    bank_account_id bigint NOT NULL REFERENCES public.driver_bank_accounts(id),
    amount numeric(14,2) NOT NULL CHECK (amount >= 50000 AND amount = trunc(amount)),
    request_key varchar(80) NOT NULL,
    status text NOT NULL CHECK (status IN ('PENDING','APPROVED','PROCESSING','PAID','REJECTED','FAILED')),
    processing_by integer REFERENCES public.users(id),
    payout_reference varchar(100) UNIQUE,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    UNIQUE (driver_id, request_key)
);
CREATE INDEX IF NOT EXISTS ix_driver_withdrawals_owner ON public.driver_withdrawals (driver_id);

CREATE OR REPLACE VIEW public.verified_driver_wallet_earnings AS
SELECT earning.id AS earning_id, earning.driver_id, earning.driver_amount AS amount,
       payment.method AS payment_method, earning.created_at
FROM public.driver_earnings earning
JOIN public.delivery_jobs job ON job.id = earning.delivery_job_id AND job.driver_id = earning.driver_id
JOIN public.deliveries delivery ON delivery.id = job.delivery_id
JOIN public.seller_orders parcel ON parcel.id = delivery.seller_order_id
JOIN public.orders orders ON orders.id = parcel.order_id
JOIN public.payments payment ON payment.order_id = orders.id
WHERE earning.status = 'PENDING' AND earning.driver_amount > 0 AND job.status = 'DELIVERED'
  AND job.delivered_at IS NOT NULL AND payment.status = 'PAID' AND orders.payment_status = 'PAID'
  AND payment.paid_at IS NOT NULL AND payment.transaction_code IS NOT NULL
  AND (
    (payment.method = 'PAYOS' AND EXISTS (
       SELECT FROM public.external_payment_attempts attempt
       JOIN public.external_payment_receipts receipt ON receipt.attempt_id = attempt.id
       WHERE attempt.order_id = orders.id AND 'PAYOS-' || attempt.reference = payment.transaction_code
         AND receipt.transaction_id = attempt.provider_transaction_id AND receipt.disposition = 'APPLIED'
         AND receipt.amount_vnd = payment.amount AND payment.amount = orders.total_amount
    ))
    OR (payment.method = 'WALLET' AND EXISTS (
       SELECT FROM public.wallet_transactions ledger JOIN public.wallets wallet ON wallet.id = ledger.wallet_id
       WHERE wallet.user_id = orders.customer_id AND ledger.tx_type = 'PAYMENT'
         AND ledger.reference_id = orders.id::text AND ledger.status = 'COMPLETED'
         AND ledger.amount = payment.amount AND payment.amount = orders.total_amount
    ))
  );

INSERT INTO public.driver_wallet_credits (earning_id, driver_id, amount, payment_method, created_at)
SELECT earning_id, driver_id, amount, payment_method, created_at FROM public.verified_driver_wallet_earnings
ON CONFLICT (earning_id) DO NOTHING;

REVOKE ALL ON public.driver_wallet_credits, public.driver_bank_accounts, public.driver_withdrawals
    FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.driver_wallet_credits, public.driver_bank_accounts, public.driver_withdrawals
    TO flower_commercial_api;
REVOKE ALL ON public.verified_driver_wallet_earnings FROM PUBLIC;
GRANT SELECT ON public.verified_driver_wallet_earnings TO flower_commercial_api;
GRANT UPDATE (verified_at, verified_by) ON public.driver_bank_accounts TO flower_commercial_api;
GRANT UPDATE (status, processing_by, payout_reference) ON public.driver_withdrawals TO flower_commercial_api;
