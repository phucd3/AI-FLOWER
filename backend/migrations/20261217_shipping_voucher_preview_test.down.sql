BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1719);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Shipping voucher preview rollback requires a TEST database';
    END IF;
    LOCK TABLE public.shipping_voucher_preview_policies, public.shipping_voucher_holds,
        public.shipping_voucher_closed_requests IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.shipping_voucher_preview_policies) OR
       EXISTS (SELECT FROM public.shipping_voucher_holds) OR EXISTS (SELECT FROM public.shipping_voucher_closed_requests) THEN
        RAISE EXCEPTION 'Preserve existing shipping voucher policy history';
    END IF;
END $$;
DROP TABLE public.shipping_voucher_holds, public.shipping_voucher_closed_requests, public.shipping_voucher_preview_policies;
DROP FUNCTION public.protect_shipping_voucher_preview_policy(), public.verify_shipping_voucher_hold();
COMMIT;
