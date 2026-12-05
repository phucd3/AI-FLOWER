-- Isolated TEST only. Never installed by the Commercial migration manifest.
DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
       OR to_regclass('public.w03_journal') IS NULL THEN
        RAISE EXCEPTION 'W04 requires a disposable W03 TEST database';
    END IF;
END
$guard$;

ALTER TABLE public.w03_journal DROP CONSTRAINT w03_journal_event_check;
ALTER TABLE public.w03_journal ADD CONSTRAINT w03_journal_event_check CHECK (event IN (
    'FUNDING','FUNDING_REVIEW','REVIEW_RELEASE','REVIEW_RETURN','ORDER_SPEND','ORDER_REFUND',
    'ORDER_COLLECTION','ORDER_PAYMENT_REVIEW','ORDER_EXTERNAL_REFUND','SELLER_SETTLEMENT','DRIVER_EARNING',
    'SELLER_COMMISSION','SELLER_REFUND_DEBT','SELLER_COD_RECOVERY','SELLER_PROMOTION_RESERVE','SELLER_CAPITAL_RETURN',
    'SELLER_WALLET_REFUND','DRIVER_COD_WALLET_REFUND','DRIVER_COD_EXTERNAL_RETURN'
));

CREATE TABLE public.w04_wallet_refund (
    id uuid PRIMARY KEY,
    source_kind text NOT NULL CHECK (source_kind IN ('SELLER_CAPITAL_DEBIT','DRIVER_COD_ADVANCE')),
    source_id text NOT NULL,
    beneficiary_id integer NOT NULL REFERENCES public.users(id),
    parcel_id integer REFERENCES public.seller_orders(id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    maker_id integer NOT NULL REFERENCES public.users(id),
    request_key uuid NOT NULL,
    maker_reason varchar(100) NOT NULL,
    maker_evidence varchar(100) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPLIED','REJECTED')),
    checker_id integer REFERENCES public.users(id),
    checker_reason varchar(100),
    checker_evidence varchar(100),
    decided_at timestamptz,
    UNIQUE(maker_id, request_key),
    CHECK ((status='PENDING') = (checker_id IS NULL AND decided_at IS NULL)),
    CHECK (status='PENDING' OR (checker_id <> maker_id AND checker_id IS NOT NULL
        AND decided_at IS NOT NULL AND checker_reason IS NOT NULL AND checker_evidence IS NOT NULL))
);
CREATE INDEX w04_refund_source ON public.w04_wallet_refund(source_kind,source_id);
CREATE INDEX w04_refund_beneficiary ON public.w04_wallet_refund(beneficiary_id,created_at DESC,id);
CREATE TRIGGER immutable_w04_terminal BEFORE UPDATE ON public.w04_wallet_refund
FOR EACH ROW EXECUTE FUNCTION public.w03_guard_terminal_decision();
-- A closed promotion with released backing may not be reactivated.
CREATE FUNCTION public.w04_guard_returned_promo() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
    IF NEW.is_active AND EXISTS (
        SELECT FROM public.w04_wallet_refund r
        JOIN public.w03_seller_capital_case c ON r.source_id=c.id::text
        WHERE r.source_kind='SELLER_CAPITAL_DEBIT' AND r.status='APPLIED'
          AND c.purpose='PROMOTION_RESERVE' AND c.target=NEW.id::text
    ) THEN
        RAISE EXCEPTION 'Promotion with returned backing requires a new funded voucher';
    END IF;
    RETURN NEW;
END
$guard$;
REVOKE ALL ON FUNCTION public.w04_guard_returned_promo() FROM PUBLIC;
CREATE TRIGGER w04_guard_returned_promo BEFORE UPDATE OF is_active ON public.vouchers
FOR EACH ROW EXECUTE FUNCTION public.w04_guard_returned_promo();
REVOKE ALL ON public.w04_wallet_refund FROM PUBLIC, flower_commercial_api;
GRANT SELECT ON public.w04_wallet_refund TO flower_commercial_api;
GRANT INSERT(id,source_kind,source_id,beneficiary_id,parcel_id,amount_vnd,maker_id,request_key,maker_reason,maker_evidence)
ON public.w04_wallet_refund TO flower_commercial_api;
GRANT UPDATE(status,checker_id,checker_reason,checker_evidence,decided_at)
ON public.w04_wallet_refund TO flower_commercial_api;
