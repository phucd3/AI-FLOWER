BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1720);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance)<>1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'Shipping voucher order rollback requires a TEST database';
    END IF;
    LOCK TABLE public.shipping_voucher_preview_policies,public.shipping_voucher_holds,
        public.external_shipments,public.shipping_voucher_order_allocations,public.shipping_voucher_order_releases
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS(SELECT FROM public.shipping_voucher_order_allocations) OR
       EXISTS(SELECT FROM public.shipping_voucher_preview_policies WHERE issued_by IS NOT NULL) THEN
        RAISE EXCEPTION 'Preserve shipping voucher history and use compatible application rollback';
    END IF;
END $$;
DROP TRIGGER shipping_voucher_manifest_link ON public.external_shipments;
DROP TRIGGER shipping_voucher_issuer_guard ON public.shipping_voucher_preview_policies;
DROP TRIGGER shipping_voucher_budget_guard ON public.shipping_voucher_holds;
ALTER TABLE public.shipping_voucher_holds DROP COLUMN quote_basis;
DROP FUNCTION public.shipping_voucher_exposure(text,integer);
DROP VIEW public.shipping_voucher_effective_groups;
DROP TABLE public.shipping_voucher_order_releases,public.shipping_voucher_order_allocations;
DROP FUNCTION public.verify_shipping_voucher_issuer(),public.verify_shipping_voucher_checkout(),
    public.verify_shipping_voucher_order_facts(),public.verify_shipping_voucher_manifest_link(),
    public.verify_shipping_voucher_release(),public.verify_shipping_voucher_budget();
REVOKE INSERT ON public.shipping_voucher_preview_policies FROM flower_commercial_api;
ALTER TABLE public.shipping_voucher_preview_policies DROP CONSTRAINT shipping_voucher_issuance_complete,
    DROP COLUMN issued_by,DROP COLUMN issued_at,DROP COLUMN budget_vnd;
COMMIT;
