DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'W04 rollback requires an isolated TEST database';
    END IF;
    LOCK TABLE public.w04_wallet_refund IN ACCESS EXCLUSIVE MODE;
    LOCK TABLE public.w03_journal IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.w04_wallet_refund)
       OR EXISTS (SELECT FROM public.w03_journal WHERE event IN ('SELLER_WALLET_REFUND','DRIVER_COD_WALLET_REFUND','DRIVER_COD_EXTERNAL_RETURN')) THEN
        RAISE EXCEPTION 'W04 rollback would destroy refund evidence';
    END IF;
END
$guard$;
DROP TRIGGER w04_guard_returned_promo ON public.vouchers;
DROP FUNCTION public.w04_guard_returned_promo();
DROP TABLE public.w04_wallet_refund;
ALTER TABLE public.w03_journal DROP CONSTRAINT w03_journal_event_check;
ALTER TABLE public.w03_journal ADD CONSTRAINT w03_journal_event_check CHECK (event IN (
    'FUNDING','FUNDING_REVIEW','REVIEW_RELEASE','REVIEW_RETURN','ORDER_SPEND','ORDER_REFUND',
    'ORDER_COLLECTION','ORDER_PAYMENT_REVIEW','ORDER_EXTERNAL_REFUND','SELLER_SETTLEMENT','DRIVER_EARNING',
    'SELLER_COMMISSION','SELLER_REFUND_DEBT','SELLER_COD_RECOVERY','SELLER_PROMOTION_RESERVE','SELLER_CAPITAL_RETURN'
));
