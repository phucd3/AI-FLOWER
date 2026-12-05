DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
       OR to_regclass('public.w041_provenance_review') IS NULL THEN
        RAISE EXCEPTION 'W05 requires a disposable W04.1 TEST database';
    END IF;
END
$guard$;

-- Source intake belongs to the independent verifier. The app can only read
-- verified source rows and record consent or a decision against an existing source.
CREATE TABLE public.w05_driver_fee_debit (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    earning_id integer NOT NULL UNIQUE REFERENCES public.driver_wallet_credits(earning_id),
    driver_id integer NOT NULL REFERENCES public.driver_profiles(id),
    job_id integer NOT NULL REFERENCES public.delivery_jobs(id),
    parcel_id integer NOT NULL REFERENCES public.seller_orders(id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    payee text NOT NULL CHECK (payee='PLATFORM'),
    debit_proof varchar(100) NOT NULL UNIQUE,
    maker_id integer NOT NULL REFERENCES public.users(id),
    checker_id integer NOT NULL REFERENCES public.users(id),
    CHECK (maker_id<>checker_id)
);

CREATE TABLE public.w05_cod_surplus (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_event_id integer NOT NULL UNIQUE REFERENCES public.delivery_events(id),
    parcel_id integer NOT NULL UNIQUE REFERENCES public.seller_orders(id),
    beneficiary_id integer NOT NULL REFERENCES public.users(id),
    due_vnd bigint NOT NULL CHECK (due_vnd > 0),
    received_vnd bigint NOT NULL CHECK (received_vnd > due_vnd),
    handed_over_vnd bigint NOT NULL CHECK (handed_over_vnd = received_vnd),
    custody text NOT NULL CHECK (custody='PLATFORM'),
    collection_proof varchar(100) NOT NULL UNIQUE,
    handoff_proof varchar(100) NOT NULL UNIQUE,
    entitlement_proof varchar(100) NOT NULL,
    maker_id integer NOT NULL REFERENCES public.users(id),
    checker_id integer NOT NULL REFERENCES public.users(id),
    CHECK (maker_id<>checker_id),
    CHECK (lower(collection_proof)<>lower(handoff_proof) AND lower(collection_proof)<>lower(entitlement_proof)
           AND lower(handoff_proof)<>lower(entitlement_proof))
);

CREATE TABLE public.w05_cod_refund_consent (
    case_id uuid PRIMARY KEY REFERENCES public.w04_wallet_refund(id),
    beneficiary_id integer NOT NULL REFERENCES public.users(id),
    request_key uuid NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    UNIQUE(beneficiary_id,request_key)
);

REVOKE ALL ON public.w05_driver_fee_debit,public.w05_cod_surplus,public.w05_cod_refund_consent FROM PUBLIC,flower_commercial_api;
GRANT SELECT ON public.w05_driver_fee_debit,public.w05_cod_surplus,public.w05_cod_refund_consent TO flower_commercial_api;
GRANT INSERT(case_id,beneficiary_id,request_key) ON public.w05_cod_refund_consent TO flower_commercial_api;

ALTER TABLE public.w04_wallet_refund ADD COLUMN movement_ref varchar(110);
GRANT UPDATE(movement_ref) ON public.w04_wallet_refund TO flower_commercial_api;
ALTER TABLE public.w04_wallet_refund ADD CHECK (movement_ref IS NULL OR (status='APPLIED' AND source_kind='COD_SURPLUS'));
ALTER TABLE public.w04_wallet_refund DROP CONSTRAINT w04_wallet_refund_source_kind_check;
ALTER TABLE public.w04_wallet_refund ADD CONSTRAINT w04_wallet_refund_source_kind_check
CHECK (source_kind IN ('SELLER_CAPITAL_DEBIT','SELLER_COMMISSION_REVENUE','DRIVER_COD_ADVANCE','DRIVER_FEE','COD_SURPLUS'));

ALTER TABLE public.w03_external_proof DROP CONSTRAINT w03_external_proof_purpose_check;
ALTER TABLE public.w03_external_proof ADD CONSTRAINT w03_external_proof_purpose_check
CHECK (purpose IN ('ORDER_REFUND','REVIEW_RETURN','SELLER_CAPITAL_RETURN','COD_SURPLUS_REFUND','COD_SURPLUS_COLLECTION','COD_SURPLUS_HANDOFF'));

ALTER TABLE public.w03_journal DROP CONSTRAINT w03_journal_event_check;
ALTER TABLE public.w03_journal ADD CONSTRAINT w03_journal_event_check CHECK (event IN (
    'FUNDING','FUNDING_REVIEW','REVIEW_RELEASE','REVIEW_RETURN','ORDER_SPEND','ORDER_REFUND',
    'ORDER_COLLECTION','ORDER_PAYMENT_REVIEW','ORDER_EXTERNAL_REFUND','SELLER_SETTLEMENT','DRIVER_EARNING',
    'SELLER_COMMISSION','SELLER_REFUND_DEBT','SELLER_COD_RECOVERY','SELLER_PROMOTION_RESERVE','SELLER_CAPITAL_RETURN',
    'SELLER_WALLET_REFUND','DRIVER_COD_WALLET_REFUND','DRIVER_COD_EXTERNAL_RETURN',
    'DRIVER_FEE_DEBIT','DRIVER_FEE_REFUND','COD_SURPLUS_RECEIVED','COD_SURPLUS_REFUND'
));
