BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1722);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance)<>1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'Local shipping voucher rollback requires a TEST database';
    END IF;
    LOCK TABLE public.shipping_voucher_preview_policies,public.local_shipping_voucher_allocations,
        public.local_shipping_voucher_releases IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.local_shipping_voucher_allocations)
       OR EXISTS (SELECT FROM public.shipping_voucher_preview_policies
                  WHERE fulfillment=ARRAY['INTERNAL'] AND issued_by IS NOT NULL) THEN
        RAISE EXCEPTION 'Preserve local shipping voucher history and use compatible application rollback';
    END IF;
END $$;

CREATE OR REPLACE VIEW public.shipping_voucher_effective_groups AS
SELECT h.id hold_id,h.customer_id,h.code,h.expires_at,
    a.order_id,a.parcel_id,r.order_id IS NOT NULL released,c.hold_id IS NOT NULL closed,
    (j.value->>'shipping_discount_vnd')::bigint discount_vnd
FROM public.shipping_voucher_holds h CROSS JOIN LATERAL jsonb_array_elements(h.allocation) j(value)
LEFT JOIN public.shipping_voucher_order_allocations a ON a.hold_id=h.id AND a.shop_id=(j.value->>'shop_id')::integer
    AND a.fulfillment=j.value->>'fulfillment'
LEFT JOIN public.shipping_voucher_order_releases r ON r.order_id=a.order_id
LEFT JOIN public.shipping_voucher_closed_requests c ON (c.hold_id,c.customer_id)=(h.id,h.customer_id);

CREATE OR REPLACE FUNCTION public.verify_shipping_voucher_issuer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NEW.fulfillment <> ARRAY['EXTERNAL'] OR NEW.issued_by IS NULL OR NOT EXISTS (
        SELECT FROM public.users u WHERE u.id=NEW.issued_by AND u.status='ACTIVE' AND (
          NEW.funding_source='PLATFORM_FUNDED' AND u.role='ADMIN' OR
          NEW.funding_source='SELLER_FUNDED' AND u.role='SELLER' AND EXISTS (
            SELECT FROM public.shops s JOIN public.sellers e ON e.id=s.seller_id
            WHERE s.id=NEW.shop_id AND s.status='ACTIVE' AND e.user_id=u.id))) THEN
        RAISE EXCEPTION 'Shipping voucher issuer does not own funding';
    END IF;
    NEW.issued_at := clock_timestamp();
    IF NEW.ends_at <= NEW.issued_at THEN RAISE EXCEPTION 'Shipping voucher expiry must follow issuance'; END IF;
    RETURN NEW;
END $$;

DROP TABLE public.local_shipping_voucher_releases,public.local_shipping_voucher_allocations;
DROP FUNCTION public.verify_local_shipping_voucher_attachment(),public.verify_local_shipping_voucher_order_facts(),
    public.verify_local_shipping_voucher_release(),public.local_shipping_voucher_can_release(integer);
COMMIT;
