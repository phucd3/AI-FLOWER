DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
       OR to_regclass('public.w04_wallet_refund') IS NULL THEN
        RAISE EXCEPTION 'W04.1 requires an isolated W04 TEST database';
    END IF;
END
$guard$;

CREATE TABLE public.w041_order_receipt_proof (
    case_id uuid PRIMARY KEY REFERENCES public.w03_funding_resolution(id),
    provider text NOT NULL CHECK (provider='PAYOS'),
    transaction_id varchar(128) NOT NULL,
    attempt_id uuid NOT NULL REFERENCES public.external_payment_attempts(id),
    order_id integer NOT NULL REFERENCES public.orders(id),
    original_transaction_id varchar(128) NOT NULL,
    payer_proof varchar(100) NOT NULL,
    entitlement_proof varchar(100) NOT NULL,
    beneficiary_id integer REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY(provider,transaction_id) REFERENCES public.external_payment_receipts(provider,transaction_id),
    FOREIGN KEY(provider,original_transaction_id) REFERENCES public.external_payment_receipts(provider,transaction_id),
    CHECK (transaction_id<>original_transaction_id AND lower(payer_proof)<>lower(entitlement_proof)),
    UNIQUE(case_id,beneficiary_id)
);
CREATE TABLE public.w041_order_receipt_consent (
    case_id uuid PRIMARY KEY,
    beneficiary_id integer NOT NULL,
    request_key uuid NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY(case_id,beneficiary_id) REFERENCES public.w041_order_receipt_proof(case_id,beneficiary_id),
    UNIQUE(beneficiary_id,request_key)
);
REVOKE ALL ON public.w041_order_receipt_proof,public.w041_order_receipt_consent FROM PUBLIC,flower_commercial_api;
GRANT SELECT ON public.w041_order_receipt_proof,public.w041_order_receipt_consent TO flower_commercial_api;
GRANT INSERT(case_id,provider,transaction_id,attempt_id,order_id,original_transaction_id,payer_proof,entitlement_proof,beneficiary_id)
ON public.w041_order_receipt_proof TO flower_commercial_api;
GRANT INSERT(case_id,beneficiary_id,request_key) ON public.w041_order_receipt_consent TO flower_commercial_api;

-- A report about missing evidence confers no entitlement and carries no balance.
CREATE TABLE public.w041_provenance_review (
    id uuid PRIMARY KEY,
    source_kind text NOT NULL CHECK (source_kind IN ('DRIVER_FEE','PARTIAL_PROMOTION','COD_OVERPAYMENT','OTHER_SELLER_CHARGE')),
    source_ref varchar(100) NOT NULL,
    maker_id integer NOT NULL REFERENCES public.users(id),
    request_key uuid NOT NULL,
    reason varchar(100) NOT NULL,
    evidence varchar(100) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    UNIQUE(source_kind,source_ref),
    UNIQUE(maker_id,request_key)
);
REVOKE ALL ON public.w041_provenance_review FROM PUBLIC,flower_commercial_api;
GRANT SELECT ON public.w041_provenance_review TO flower_commercial_api;
GRANT INSERT(id,source_kind,source_ref,maker_id,request_key,reason,evidence)
ON public.w041_provenance_review TO flower_commercial_api;

ALTER TABLE public.w04_wallet_refund DROP CONSTRAINT w04_wallet_refund_source_kind_check;
ALTER TABLE public.w04_wallet_refund ADD CONSTRAINT w04_wallet_refund_source_kind_check
CHECK (source_kind IN ('SELLER_CAPITAL_DEBIT','SELLER_COMMISSION_REVENUE','DRIVER_COD_ADVANCE'));
