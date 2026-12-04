-- Isolated W03 only. Leave the installed Commercial and W02 manifests unchanged.
DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
       OR to_regclass('public.payment_policy_rules') IS NULL THEN
        RAISE EXCEPTION 'W03 requires a disposable W02 TEST database';
    END IF;
END
$guard$;

CREATE TABLE public.w03_custody_checkpoint (
    id uuid PRIMARY KEY,
    bank_vnd bigint NOT NULL CHECK (bank_vnd >= 0),
    provider_vnd bigint NOT NULL CHECK (provider_vnd >= 0),
    transit_vnd bigint NOT NULL CHECK (transit_vnd >= 0),
    driver_cash_vnd bigint NOT NULL CHECK (driver_cash_vnd >= 0),
    observed_at timestamptz NOT NULL UNIQUE CHECK (observed_at <= statement_timestamp()),
    valid_until timestamptz NOT NULL CHECK (observed_at < valid_until AND valid_until <= observed_at + interval '24 hours'),
    maker_id integer NOT NULL REFERENCES public.users(id),
    checker_id integer NOT NULL REFERENCES public.users(id),
    evidence_ref varchar(100) NOT NULL CHECK (length(trim(evidence_ref)) >= 8),
    CHECK (maker_id <> checker_id)
);
CREATE TRIGGER immutable_w03_custody BEFORE INSERT OR UPDATE OR DELETE ON public.w03_custody_checkpoint
FOR EACH ROW EXECUTE FUNCTION public.check_payment_policy_publication();

CREATE TABLE public.w03_refund_consent (
    case_id varchar(64) PRIMARY KEY REFERENCES public.financial_cases(id),
    customer_id integer NOT NULL REFERENCES public.users(id),
    request_key uuid NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    UNIQUE(customer_id, request_key)
);

CREATE TABLE public.w03_funding_resolution (
    id uuid PRIMARY KEY,
    provider text NOT NULL,
    transaction_id varchar(128) NOT NULL,
    action text NOT NULL CHECK (action IN ('RELEASE','RETURN')),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','RELEASED','RETURNED','REJECTED')),
    request_key uuid NOT NULL,
    maker_id integer NOT NULL REFERENCES public.users(id),
    maker_reason varchar(100) NOT NULL CHECK (length(trim(maker_reason)) >= 8),
    maker_evidence varchar(100) NOT NULL CHECK (length(trim(maker_evidence)) >= 8),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    checker_id integer REFERENCES public.users(id),
    checker_reason varchar(100),
    checker_evidence varchar(100),
    decision_at timestamptz,
    movement_ref varchar(100),
    ledger_id integer UNIQUE REFERENCES public.wallet_transactions(id),
    UNIQUE(maker_id, request_key),
    CHECK ((status='PENDING') = (checker_id IS NULL)),
    CHECK ((status='PENDING') = (decision_at IS NULL)),
    CHECK (checker_id IS NULL OR (checker_id <> maker_id AND nullif(trim(checker_reason),'') IS NOT NULL
        AND nullif(trim(checker_evidence),'') IS NOT NULL)),
    CHECK (status<>'RELEASED' OR action='RELEASE'),
    CHECK (status<>'RETURNED' OR action='RETURN'),
    CHECK ((status='RELEASED') = (ledger_id IS NOT NULL)),
    CHECK ((status='RETURNED') = (movement_ref IS NOT NULL)),
    FOREIGN KEY(provider, transaction_id) REFERENCES public.external_payment_receipts(provider, transaction_id)
);
CREATE UNIQUE INDEX w03_resolution_one_active ON public.w03_funding_resolution(provider, transaction_id)
WHERE status IN ('PENDING','RELEASED','RETURNED');

CREATE TABLE public.w03_seller_capital_case (
    id uuid PRIMARY KEY,
    seller_id integer NOT NULL REFERENCES public.sellers(id),
    purpose text NOT NULL CHECK (purpose IN ('COMMISSION','REFUND_DEBT','COD_RECOVERY','PROMOTION_RESERVE','CAPITAL_RETURN')),
    target text NOT NULL CHECK (length(target) BETWEEN 1 AND 100),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    request_key uuid NOT NULL,
    maker_id integer NOT NULL REFERENCES public.users(id),
    maker_evidence varchar(100) NOT NULL,
    maker_reason varchar(100) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPLIED','REJECTED')),
    checker_id integer REFERENCES public.users(id),
    checker_evidence varchar(100),
    checker_reason varchar(100),
    decided_at timestamptz,
    movement_ref varchar(100),
    UNIQUE(maker_id,request_key),
    CHECK ((status='PENDING') = (checker_id IS NULL)),
    CHECK ((status='PENDING') = (decided_at IS NULL)),
    CHECK (checker_id IS NULL OR (checker_id <> maker_id AND checker_evidence IS NOT NULL AND checker_reason IS NOT NULL)),
    CHECK ((status='APPLIED' AND purpose='CAPITAL_RETURN') = (movement_ref IS NOT NULL))
);

CREATE FUNCTION public.w03_guard_terminal_decision() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
    IF OLD.status <> 'PENDING' OR NEW.status = 'PENDING' THEN
        RAISE EXCEPTION 'Only pending W03 decisions can be finalized';
    END IF;
    RETURN NEW;
END
$guard$;
REVOKE ALL ON FUNCTION public.w03_guard_terminal_decision() FROM PUBLIC;
CREATE TRIGGER w03_funding_terminal BEFORE UPDATE ON public.w03_funding_resolution
FOR EACH ROW EXECUTE FUNCTION public.w03_guard_terminal_decision();
CREATE TRIGGER w03_seller_capital_terminal BEFORE UPDATE ON public.w03_seller_capital_case
FOR EACH ROW EXECUTE FUNCTION public.w03_guard_terminal_decision();

CREATE TABLE public.w03_callback_inbox (
    provider text NOT NULL CHECK (provider='PAYOS'),
    transaction_id varchar(128) NOT NULL,
    order_code bigint NOT NULL CHECK (order_code>0),
    link_id varchar(128) NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd>0),
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (provider,transaction_id)
);
REVOKE ALL ON public.w03_callback_inbox FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.w03_callback_inbox TO flower_commercial_api;

CREATE TABLE public.w03_external_proof (
    movement_ref varchar(100) PRIMARY KEY CHECK (movement_ref = lower(movement_ref)),
    purpose text NOT NULL CHECK (purpose IN ('ORDER_REFUND','REVIEW_RETURN','SELLER_CAPITAL_RETURN')),
    subject_ref varchar(128) NOT NULL,
    UNIQUE(purpose, subject_ref)
);

-- One row is one balanced posting pair, so a half-written pair is not representable.
CREATE TABLE public.w03_journal (
    event text NOT NULL CHECK (event IN (
        'FUNDING','FUNDING_REVIEW','REVIEW_RELEASE','REVIEW_RETURN','ORDER_SPEND','ORDER_REFUND',
        'ORDER_COLLECTION','ORDER_PAYMENT_REVIEW','ORDER_EXTERNAL_REFUND','SELLER_SETTLEMENT','DRIVER_EARNING',
        'SELLER_COMMISSION','SELLER_REFUND_DEBT','SELLER_COD_RECOVERY','SELLER_PROMOTION_RESERVE','SELLER_CAPITAL_RETURN'
    )),
    source_ref varchar(160) NOT NULL,
    debit_account text NOT NULL,
    credit_account text NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    subject_id integer REFERENCES public.users(id),
    order_id integer REFERENCES public.orders(id),
    parcel_id integer REFERENCES public.seller_orders(id),
    payment_id integer REFERENCES public.payments(id),
    refund_case_id varchar(64) REFERENCES public.financial_cases(id),
    wallet_ledger_id integer UNIQUE REFERENCES public.wallet_transactions(id),
    actor_id integer REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY(event, source_ref),
    CHECK (debit_account <> credit_account),
    CHECK (event <> 'ORDER_REFUND' OR (order_id IS NOT NULL AND parcel_id IS NOT NULL
           AND payment_id IS NOT NULL AND refund_case_id IS NOT NULL AND wallet_ledger_id IS NOT NULL))
);

REVOKE ALL ON public.w03_custody_checkpoint, public.w03_refund_consent, public.w03_funding_resolution,
    public.w03_external_proof, public.w03_journal FROM PUBLIC, flower_commercial_api;
GRANT SELECT ON public.w03_custody_checkpoint TO flower_commercial_api;
GRANT SELECT, INSERT ON public.w03_refund_consent, public.w03_funding_resolution, public.w03_external_proof,
    public.w03_journal TO flower_commercial_api;
GRANT UPDATE(status, checker_id, checker_reason, checker_evidence, decision_at, movement_ref, ledger_id)
    ON public.w03_funding_resolution TO flower_commercial_api;

REVOKE ALL ON public.w03_seller_capital_case FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.w03_seller_capital_case TO flower_commercial_api;
GRANT UPDATE(status,checker_id,checker_evidence,checker_reason,decided_at,movement_ref)
ON public.w03_seller_capital_case TO flower_commercial_api;
