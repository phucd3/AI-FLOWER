BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT FROM public.carrier_shop_vouchers) THEN
        RAISE EXCEPTION 'Preserve carrier three-layer voucher history and refunds';
    END IF;
END $$;

DROP TRIGGER carrier_shop_voucher_applied_refund ON public.financial_cases;
DROP TRIGGER carrier_shop_voucher_manifest_proof ON public.external_shipments;
DROP TABLE public.carrier_shop_voucher_releases, public.carrier_shop_voucher_refunds,
           public.carrier_shop_voucher_items, public.carrier_shop_vouchers;
DROP FUNCTION public.record_carrier_shop_voucher_refund(), public.guard_carrier_shop_voucher(),
              public.preserve_carrier_shop_voucher(), public.guard_carrier_shop_voucher_release();

COMMIT;
