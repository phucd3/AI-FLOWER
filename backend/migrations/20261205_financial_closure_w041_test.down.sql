DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'W04.1 rollback requires isolated TEST';
    END IF;
    LOCK TABLE public.w041_order_receipt_proof,public.w041_order_receipt_consent,public.w041_provenance_review,public.w04_wallet_refund IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.w041_order_receipt_proof) OR EXISTS (SELECT FROM public.w041_provenance_review)
       OR EXISTS (SELECT FROM public.w04_wallet_refund WHERE source_kind='SELLER_COMMISSION_REVENUE') THEN
        RAISE EXCEPTION 'Rollback would remove W04.1 financial evidence';
    END IF;
END
$guard$;
ALTER TABLE public.w04_wallet_refund DROP CONSTRAINT w04_wallet_refund_source_kind_check;
ALTER TABLE public.w04_wallet_refund ADD CONSTRAINT w04_wallet_refund_source_kind_check
CHECK (source_kind IN ('SELLER_CAPITAL_DEBIT','DRIVER_COD_ADVANCE'));
DROP TABLE public.w041_order_receipt_consent,public.w041_order_receipt_proof,public.w041_provenance_review;
