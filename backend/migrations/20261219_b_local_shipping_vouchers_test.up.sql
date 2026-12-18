-- Internal COD allocation is separate from the carrier manifest and prepaid accounting.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1722);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance)<>1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'Local shipping vouchers require a TEST database';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.verify_shipping_voucher_issuer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NEW.fulfillment NOT IN (ARRAY['EXTERNAL'], ARRAY['INTERNAL']) OR NEW.issued_by IS NULL OR NOT EXISTS (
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

CREATE TABLE public.local_shipping_voucher_allocations (
    hold_id uuid NOT NULL REFERENCES public.shipping_voucher_holds(id) ON DELETE RESTRICT,
    shop_id integer NOT NULL REFERENCES public.shops(id) ON DELETE RESTRICT,
    order_id integer NOT NULL UNIQUE REFERENCES public.orders(id) ON DELETE RESTRICT,
    parcel_id integer PRIMARY KEY REFERENCES public.seller_orders(id) ON DELETE RESTRICT,
    snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (hold_id,shop_id)
);

CREATE TABLE public.local_shipping_voucher_releases (
    order_id integer PRIMARY KEY REFERENCES public.local_shipping_voucher_allocations(order_id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE OR REPLACE VIEW public.shipping_voucher_effective_groups AS
SELECT h.id hold_id,h.customer_id,h.code,h.expires_at,
    coalesce(a.order_id,l.order_id) order_id,coalesce(a.parcel_id,l.parcel_id) parcel_id,
    r.order_id IS NOT NULL OR lr.order_id IS NOT NULL released,c.hold_id IS NOT NULL closed,
    (j.value->>'shipping_discount_vnd')::bigint discount_vnd
FROM public.shipping_voucher_holds h CROSS JOIN LATERAL jsonb_array_elements(h.allocation) j(value)
LEFT JOIN public.shipping_voucher_order_allocations a ON a.hold_id=h.id AND a.shop_id=(j.value->>'shop_id')::integer
    AND a.fulfillment=j.value->>'fulfillment'
LEFT JOIN public.shipping_voucher_order_releases r ON r.order_id=a.order_id
LEFT JOIN public.local_shipping_voucher_allocations l ON l.hold_id=h.id AND l.shop_id=(j.value->>'shop_id')::integer
    AND j.value->>'fulfillment'='INTERNAL'
LEFT JOIN public.local_shipping_voucher_releases lr ON lr.order_id=l.order_id
LEFT JOIN public.shipping_voucher_closed_requests c ON (c.hold_id,c.customer_id)=(h.id,h.customer_id);

CREATE FUNCTION public.verify_local_shipping_voucher_attachment() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE policy_code text; driver_rate numeric;
BEGIN
    SELECT h.code INTO STRICT policy_code FROM public.shipping_voucher_holds h WHERE h.id=NEW.hold_id;
    PERFORM pg_advisory_xact_lock(414914059,hashtext(policy_code));
    NEW.created_at:=clock_timestamp();
    driver_rate:=(NEW.snapshot->>'driver_earning_rate')::numeric;
    IF driver_rate IS NULL OR driver_rate NOT BETWEEN 0 AND 1 OR NOT EXISTS (
        SELECT FROM public.shipping_voucher_holds h
        JOIN public.shipping_voucher_preview_policies p ON p.code=h.code
        CROSS JOIN LATERAL jsonb_array_elements(h.allocation) g(value)
        WHERE h.id=NEW.hold_id AND h.expires_at>NEW.created_at AND p.ends_at>NEW.created_at AND p.issued_by IS NOT NULL
          AND p.fulfillment=ARRAY['INTERNAL'] AND g.value->>'fulfillment'='INTERNAL'
          AND (g.value->>'shop_id')::integer=NEW.shop_id
          AND NEW.snapshot=(g.value || jsonb_build_object('voucher_code',h.code,'hold_id',h.id::text))
          AND (g.value->>'driver_entitlement_vnd')::numeric=round((g.value->>'original_shipping_vnd')::numeric * driver_rate)
          AND NOT EXISTS(SELECT FROM public.shipping_voucher_closed_requests c WHERE c.customer_id=h.customer_id AND c.hold_id=h.id)
    ) THEN RAISE EXCEPTION 'Local shipping voucher held allocation mismatch'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_local_shipping_voucher_order_facts() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE seller_funding bigint := (NEW.snapshot->>'seller_funded_vnd')::bigint;
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.shipping_voucher_holds h
        JOIN public.orders o ON o.id=NEW.order_id AND o.customer_id=h.customer_id AND o.delivery_type<>'EXTERNAL'
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id AND origin.data_mode='TEST'
            AND origin.source='TEST' AND origin.money_version=1
        JOIN public.seller_orders s ON s.id=NEW.parcel_id AND s.order_id=o.id AND s.shop_id=NEW.shop_id
            AND s.fulfillment_method='INTERNAL'
        JOIN public.shops shop ON shop.id=s.shop_id AND shop.seller_id=s.seller_id
        JOIN public.payments p ON p.order_id=o.id AND p.method='COD' AND p.amount=o.total_amount AND p.status='PENDING'
        JOIN public.deliveries d ON d.seller_order_id=s.id AND d.shop_id=s.shop_id AND d.delivery_type=o.delivery_type
        WHERE h.id=NEW.hold_id AND o.payment_status IN ('UNPAID','PENDING')
          AND o.subtotal=(NEW.snapshot->>'gross_goods_vnd')::numeric AND s.subtotal>0
          AND o.delivery_fee=d.delivery_fee AND d.delivery_fee=(NEW.snapshot->>'customer_shipping_vnd')::numeric
          AND d.delivery_date=(NEW.snapshot->>'service_date')::date AND o.requested_delivery_date=d.delivery_date
          AND o.total_amount=s.subtotal+d.delivery_fee AND o.total_amount>=1000
          AND o.total_amount=trunc(o.total_amount)
          AND s.subtotal=(SELECT sum(i.line_total) FROM public.order_items i
                          WHERE i.order_id=o.id AND i.shop_id=s.shop_id AND i.seller_id=s.seller_id)
          AND NOT EXISTS(SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>s.id)
          AND (seller_funding=0 OR EXISTS(
              SELECT FROM public.local_shipping_funding_events f WHERE f.parcel_id=s.id
                AND f.kind='HOLD' AND f.amount_vnd=seller_funding
          ))
    ) THEN RAISE EXCEPTION 'Local shipping voucher order and funding do not reconcile'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.local_shipping_voucher_can_release(target_order integer) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
    SELECT EXISTS (
        SELECT FROM public.local_shipping_voucher_allocations a
        JOIN public.orders o ON o.id=a.order_id AND o.status='CANCELLED'
        JOIN public.seller_orders s ON s.id=a.parcel_id AND s.status='CANCELLED'
        JOIN public.payments p ON p.order_id=o.id AND p.method='COD' AND p.status=o.payment_status
        JOIN public.deliveries d ON d.seller_order_id=s.id
        WHERE a.order_id=target_order AND p.status IN ('CANCELLED','EXPIRED','FAILED')
          AND NOT EXISTS(SELECT FROM public.seller_settlements st WHERE st.seller_order_id=a.parcel_id)
          AND NOT EXISTS (
              SELECT FROM public.delivery_events e WHERE e.delivery_id=d.id AND (
                  e.to_status IN ('PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','RETURN_PENDING','DELIVERED')
                  OR (e.event_type='COD_COLLECTION_REPORTED' AND e.metadata->>'outcome'='COLLECTED')
                  OR (e.event_type IN ('COD_DRIVER_ADVANCE','COD_SELLER_ADVANCE_RECEIPT')
                      AND e.metadata->>'outcome'='COLLECTED'
                      AND NOT EXISTS (
                          SELECT FROM public.delivery_events returned
                          WHERE returned.delivery_job_id=e.delivery_job_id AND returned.id>e.id AND returned.event_type IN
                              ('COD_ADVANCE_RETURN_RECEIVED','COD_ADMIN_ADVANCE_REIMBURSED')
                      ))
              )
          )
    );
$$;

CREATE FUNCTION public.verify_local_shipping_voucher_release() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE policy_code text;
BEGIN
    SELECT h.code INTO STRICT policy_code FROM public.local_shipping_voucher_allocations a
      JOIN public.shipping_voucher_holds h ON h.id=a.hold_id WHERE a.order_id=NEW.order_id;
    PERFORM pg_advisory_xact_lock(414914059,hashtext(policy_code));
    IF NOT public.local_shipping_voucher_can_release(NEW.order_id) OR EXISTS (
        SELECT FROM public.local_shipping_voucher_allocations a
        WHERE a.order_id=NEW.order_id AND (a.snapshot->>'seller_funded_vnd')::bigint>0
          AND NOT EXISTS (
              SELECT FROM public.local_shipping_funding_events f WHERE f.parcel_id=a.parcel_id
                AND f.kind='RELEASE' AND f.amount_vnd=(a.snapshot->>'seller_funded_vnd')::bigint
          )
    ) THEN RAISE EXCEPTION 'Local shipping voucher requires verified pre-handoff cancellation and funding release'; END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER local_shipping_voucher_attach BEFORE INSERT ON public.local_shipping_voucher_allocations
FOR EACH ROW EXECUTE FUNCTION public.verify_local_shipping_voucher_attachment();
CREATE CONSTRAINT TRIGGER local_shipping_voucher_order_facts AFTER INSERT ON public.local_shipping_voucher_allocations
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_local_shipping_voucher_order_facts();
CREATE CONSTRAINT TRIGGER local_shipping_voucher_release_facts AFTER INSERT ON public.local_shipping_voucher_releases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_local_shipping_voucher_release();
CREATE TRIGGER local_shipping_voucher_immutable BEFORE UPDATE OR DELETE ON public.local_shipping_voucher_allocations
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER local_shipping_voucher_no_truncate BEFORE TRUNCATE ON public.local_shipping_voucher_allocations
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER local_shipping_voucher_release_immutable BEFORE UPDATE OR DELETE ON public.local_shipping_voucher_releases
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER local_shipping_voucher_release_no_truncate BEFORE TRUNCATE ON public.local_shipping_voucher_releases
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
REVOKE ALL ON public.local_shipping_voucher_allocations,public.local_shipping_voucher_releases FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.local_shipping_voucher_allocations,public.local_shipping_voucher_releases TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.verify_local_shipping_voucher_attachment(), public.verify_local_shipping_voucher_order_facts(),
    public.verify_local_shipping_voucher_release(), public.local_shipping_voucher_can_release(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.local_shipping_voucher_can_release(integer) TO flower_commercial_api;
COMMIT;
