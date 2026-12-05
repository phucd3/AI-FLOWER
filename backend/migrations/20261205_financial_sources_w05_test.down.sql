DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'W05 rollback requires isolated TEST';
    END IF;
    LOCK TABLE public.w05_driver_fee_debit,public.w05_cod_surplus,public.w05_cod_refund_consent,
        public.w04_wallet_refund,public.w03_journal IN ACCESS EXCLUSIVE MODE;
    IF EXISTS(SELECT FROM public.w05_driver_fee_debit) OR EXISTS(SELECT FROM public.w05_cod_surplus)
       OR EXISTS(SELECT FROM public.w04_wallet_refund WHERE source_kind IN ('DRIVER_FEE','COD_SURPLUS'))
       OR EXISTS(SELECT FROM public.w03_journal WHERE event IN ('DRIVER_FEE_DEBIT','DRIVER_FEE_REFUND','COD_SURPLUS_RECEIVED','COD_SURPLUS_REFUND')) THEN
        RAISE EXCEPTION 'Rollback would remove W05 financial evidence';
    END IF;
END
$guard$;
DROP TABLE public.w05_driver_fee_debit,public.w05_cod_surplus,public.w05_cod_refund_consent;
ALTER TABLE public.w04_wallet_refund DROP COLUMN movement_ref;
ALTER TABLE public.w04_wallet_refund DROP CONSTRAINT w04_wallet_refund_source_kind_check;
ALTER TABLE public.w04_wallet_refund ADD CONSTRAINT w04_wallet_refund_source_kind_check
CHECK (source_kind IN ('SELLER_CAPITAL_DEBIT','SELLER_COMMISSION_REVENUE','DRIVER_COD_ADVANCE'));
ALTER TABLE public.w03_external_proof DROP CONSTRAINT w03_external_proof_purpose_check;
ALTER TABLE public.w03_external_proof ADD CONSTRAINT w03_external_proof_purpose_check
CHECK (purpose IN ('ORDER_REFUND','REVIEW_RETURN','SELLER_CAPITAL_RETURN'));
ALTER TABLE public.w03_journal DROP CONSTRAINT w03_journal_event_check;
ALTER TABLE public.w03_journal ADD CONSTRAINT w03_journal_event_check CHECK (event IN (
    'FUNDING','FUNDING_REVIEW','REVIEW_RELEASE','REVIEW_RETURN','ORDER_SPEND','ORDER_REFUND',
    'ORDER_COLLECTION','ORDER_PAYMENT_REVIEW','ORDER_EXTERNAL_REFUND','SELLER_SETTLEMENT','DRIVER_EARNING',
    'SELLER_COMMISSION','SELLER_REFUND_DEBT','SELLER_COD_RECOVERY','SELLER_PROMOTION_RESERVE','SELLER_CAPITAL_RETURN',
    'SELLER_WALLET_REFUND','DRIVER_COD_WALLET_REFUND','DRIVER_COD_EXTERNAL_RETURN'
));
