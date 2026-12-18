BEGIN;
DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST'
       OR EXISTS (SELECT FROM public.local_shop_vouchers) THEN
        RAISE EXCEPTION 'Cannot remove domestic voucher evidence';
    END IF;
END $$;
DROP TRIGGER local_shop_voucher_applied_refund ON public.financial_cases;
DROP TABLE public.local_shop_voucher_adjustments, public.local_shop_voucher_releases, public.local_shop_voucher_items, public.local_shop_vouchers;
DROP FUNCTION public.record_local_shop_voucher_refund();
DROP FUNCTION public.guard_local_shop_voucher_release(), public.guard_local_shop_voucher(), public.preserve_local_shop_voucher();
COMMIT;
