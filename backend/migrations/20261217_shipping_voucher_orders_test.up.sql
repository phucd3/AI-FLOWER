-- Additive TEST migration. Existing voucher holds and legacy orders are preserved.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1720);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'Shipping voucher orders require a TEST database';
    END IF;
END $$;

ALTER TABLE public.shipping_voucher_preview_policies
    ADD COLUMN issued_by integer REFERENCES public.users(id) ON DELETE RESTRICT,
    ADD COLUMN issued_at timestamptz,
    ADD COLUMN budget_vnd bigint CHECK (budget_vnd BETWEEN 1 AND 999999999999),
    ADD CONSTRAINT shipping_voucher_issuance_complete CHECK (
        (issued_by IS NULL AND issued_at IS NULL AND budget_vnd IS NULL) OR
        (issued_by IS NOT NULL AND issued_at IS NOT NULL AND budget_vnd IS NOT NULL));

CREATE FUNCTION public.verify_shipping_voucher_issuer() RETURNS trigger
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
CREATE TRIGGER shipping_voucher_issuer_guard BEFORE INSERT ON public.shipping_voucher_preview_policies
FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_issuer();
GRANT INSERT ON public.shipping_voucher_preview_policies TO flower_commercial_api;

CREATE TABLE public.shipping_voucher_order_allocations (
    hold_id uuid NOT NULL REFERENCES public.shipping_voucher_holds(id) ON DELETE RESTRICT,
    shop_id integer NOT NULL REFERENCES public.shops(id) ON DELETE RESTRICT,
    fulfillment text NOT NULL CHECK (fulfillment='EXTERNAL'),
    order_id integer NOT NULL UNIQUE REFERENCES public.orders(id) ON DELETE RESTRICT,
    parcel_id integer NOT NULL UNIQUE REFERENCES public.seller_orders(id) ON DELETE RESTRICT,
    snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (hold_id,shop_id,fulfillment)
);

CREATE TABLE public.shipping_voucher_order_releases (
    order_id integer PRIMARY KEY REFERENCES public.shipping_voucher_order_allocations(order_id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE VIEW public.shipping_voucher_effective_groups AS
SELECT h.id hold_id,h.customer_id,h.code,h.expires_at,
    a.order_id,a.parcel_id,r.order_id IS NOT NULL released,c.hold_id IS NOT NULL closed,
    (j.value->>'shipping_discount_vnd')::bigint discount_vnd
FROM public.shipping_voucher_holds h CROSS JOIN LATERAL jsonb_array_elements(h.allocation) j(value)
LEFT JOIN public.shipping_voucher_order_allocations a ON a.hold_id=h.id AND a.shop_id=(j.value->>'shop_id')::integer
    AND a.fulfillment=j.value->>'fulfillment'
LEFT JOIN public.shipping_voucher_order_releases r ON r.order_id=a.order_id
LEFT JOIN public.shipping_voucher_closed_requests c ON (c.hold_id,c.customer_id)=(h.id,h.customer_id);

CREATE FUNCTION public.shipping_voucher_exposure(voucher_code text,buyer integer)
RETURNS TABLE(active_uses bigint,customer_uses bigint,reserved_vnd numeric,used_vnd numeric)
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
  WITH groups AS (
    SELECT *, order_id IS NULL AND NOT closed AND expires_at>clock_timestamp() AS reserved,
              order_id IS NOT NULL AND NOT released AS used
    FROM public.shipping_voucher_effective_groups WHERE code=voucher_code
  )
  SELECT count(DISTINCT hold_id) FILTER (WHERE reserved OR used),
         count(DISTINCT hold_id) FILTER (WHERE (reserved OR used) AND customer_id=buyer),
         coalesce(sum(discount_vnd) FILTER (WHERE reserved),0),coalesce(sum(discount_vnd) FILTER (WHERE used),0)
  FROM groups;
$$;

ALTER TABLE public.shipping_voucher_holds ADD COLUMN quote_basis jsonb
    CHECK (quote_basis IS NULL OR
        (jsonb_typeof(quote_basis)='array' AND jsonb_array_length(quote_basis) BETWEEN 1 AND 20));

CREATE FUNCTION public.verify_shipping_voucher_budget() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE policy public.shipping_voucher_preview_policies; exposure record; calculated_vnd numeric; reconciled boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(414914059,hashtext(NEW.code));
    SELECT * INTO STRICT policy FROM public.shipping_voucher_preview_policies WHERE code=NEW.code;
    SELECT * INTO exposure FROM public.shipping_voucher_exposure(NEW.code,NEW.customer_id);
    IF policy.budget_vnd IS NULL THEN RETURN NEW; END IF;
    IF exposure.reserved_vnd+exposure.used_vnd+NEW.discount_vnd>policy.budget_vnd
          OR exposure.active_uses>=policy.usage_limit OR exposure.customer_uses>=policy.per_customer_limit THEN
        RAISE EXCEPTION 'Shipping voucher funding or quota exceeded';
    END IF;
    IF NEW.quote_basis IS NULL OR EXISTS (
        SELECT FROM jsonb_to_recordset(NEW.quote_basis) AS q(shop_id integer, fulfillment text,
            destination text, gross_goods_vnd bigint, original_shipping_vnd bigint)
        GROUP BY q.shop_id,q.fulfillment HAVING count(*)>1 OR q.shop_id IS NULL OR q.fulfillment IS NULL
    ) THEN RAISE EXCEPTION 'Shipping voucher requires distinct quoted groups'; END IF;
    WITH eligible AS (
        SELECT q.* FROM jsonb_to_recordset(NEW.quote_basis) AS q(shop_id integer, fulfillment text,
            destination text, gross_goods_vnd bigint, original_shipping_vnd bigint)
        WHERE q.original_shipping_vnd BETWEEN 1 AND 9999999999 AND q.gross_goods_vnd BETWEEN 0 AND 9999999999
          AND q.fulfillment=ANY(policy.fulfillment) AND (policy.shop_id IS NULL OR q.shop_id=policy.shop_id)
          AND q.destination ~ '^[0-9]{2}$'
          AND (cardinality(policy.destination_codes)=0 OR q.destination=ANY(policy.destination_codes))
    ), totals AS (
        SELECT sum(original_shipping_vnd) freight, sum(gross_goods_vnd) goods FROM eligible
    ), discount AS (
        SELECT freight, least(freight, policy.max_discount_vnd, coalesce(policy.fixed_vnd,
            round(freight * policy.percentage_bps / 10000,0))) amount
        FROM totals WHERE goods>=policy.min_subtotal_vnd AND freight>0
    ), split AS (
        SELECT e.*, d.amount, round(d.amount * sum(e.original_shipping_vnd) OVER (ORDER BY e.shop_id,e.fulfillment)
                                   / d.freight,0) cumulative
        FROM eligible e CROSS JOIN discount d
    ), shares AS (
        SELECT *, cumulative-lag(cumulative,1,0::numeric) OVER (ORDER BY shop_id,fulfillment) share FROM split
    ), expected AS (
        SELECT * FROM shares WHERE share>0
    ), actual AS (
        SELECT * FROM jsonb_to_recordset(NEW.allocation) AS a(shop_id integer, fulfillment text,
            destination text, gross_goods_vnd bigint, original_shipping_vnd bigint, shipping_discount_vnd bigint)
    )
    SELECT max(expected.amount), bool_and(expected.share IS NOT DISTINCT FROM actual.shipping_discount_vnd
                    AND expected.original_shipping_vnd IS NOT DISTINCT FROM actual.original_shipping_vnd
                    AND expected.gross_goods_vnd IS NOT DISTINCT FROM actual.gross_goods_vnd
                    AND expected.destination IS NOT DISTINCT FROM actual.destination)
      INTO calculated_vnd,reconciled FROM expected FULL JOIN actual USING (shop_id,fulfillment);
    IF calculated_vnd IS DISTINCT FROM NEW.discount_vnd OR reconciled IS NOT TRUE THEN
        RAISE EXCEPTION 'Shipping voucher hold exceeds its quoted policy allocation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER shipping_voucher_budget_guard BEFORE INSERT ON public.shipping_voucher_holds
FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_budget();

CREATE FUNCTION public.verify_shipping_voucher_checkout() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE policy_code text;
BEGIN
    SELECT h.code INTO STRICT policy_code FROM public.shipping_voucher_holds h WHERE h.id=NEW.hold_id;
    PERFORM pg_advisory_xact_lock(414914059,hashtext(policy_code));
    NEW.created_at:=clock_timestamp();
    IF NOT EXISTS (
        SELECT FROM public.shipping_voucher_holds h
        JOIN public.shipping_voucher_preview_policies p ON p.code=h.code
        CROSS JOIN LATERAL jsonb_array_elements(h.allocation) g(value)
        WHERE h.id=NEW.hold_id AND h.expires_at>NEW.created_at AND p.ends_at>NEW.created_at AND p.issued_by IS NOT NULL
          AND (g.value->>'shop_id')::integer=NEW.shop_id AND g.value->>'fulfillment'=NEW.fulfillment
          AND NEW.snapshot=g.value || jsonb_build_object('voucher_code',h.code,'hold_id',h.id::text)
          AND NOT EXISTS(SELECT FROM public.shipping_voucher_closed_requests WHERE customer_id=h.customer_id AND hold_id=h.id)
    ) THEN RAISE EXCEPTION 'Shipping voucher held allocation mismatch'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_shipping_voucher_order_facts() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.shipping_voucher_holds h
        JOIN public.orders o ON o.id=NEW.order_id AND o.customer_id=h.customer_id AND o.delivery_type='EXTERNAL'
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
        JOIN public.seller_orders s ON s.id=NEW.parcel_id AND s.order_id=o.id AND s.shop_id=NEW.shop_id AND s.fulfillment_method='EXTERNAL'
        JOIN public.payments p ON p.order_id=o.id AND p.method='PAYOS' AND p.amount=o.total_amount AND p.status='PENDING'
        JOIN public.external_shipments x ON x.parcel_id=s.id AND x.order_id=o.id
        WHERE h.id=NEW.hold_id AND x.snapshot::jsonb->'shipping_voucher'=NEW.snapshot
          AND o.subtotal=(NEW.snapshot->>'gross_goods_vnd')::numeric
          AND o.total_amount=s.subtotal + x.freight_vnd AND o.delivery_fee=x.freight_vnd
          AND x.freight_vnd=(NEW.snapshot->>'customer_shipping_vnd')::numeric
          AND (x.snapshot->'tariff'->>'destination_code')=NEW.snapshot->>'destination'
          AND x.dispatch_date=(NEW.snapshot->>'service_date')::date
          AND (NEW.snapshot->>'original_shipping_vnd')::numeric=(x.snapshot->'tariff'->>'base_fee_vnd')::numeric
            + ceil(greatest(0,(x.snapshot->>'billable_g')::numeric-(x.snapshot->'tariff'->>'included_g')::numeric)
                   /(x.snapshot->'tariff'->>'step_g')::numeric)*(x.snapshot->'tariff'->>'step_fee_vnd')::numeric
          AND NOT EXISTS(SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>s.id)
    ) THEN RAISE EXCEPTION 'Shipping voucher order and payment do not reconcile'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_shipping_voucher_manifest_link() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF ((NEW.snapshot::jsonb ? 'shipping_voucher') OR NEW.freight_vnd<(NEW.snapshot->'tariff'->>'base_fee_vnd')::numeric
        +ceil(greatest(0,(NEW.snapshot->>'billable_g')::numeric-(NEW.snapshot->'tariff'->>'included_g')::numeric)
            /(NEW.snapshot->'tariff'->>'step_g')::numeric)*(NEW.snapshot->'tariff'->>'step_fee_vnd')::numeric) AND NOT EXISTS (
        SELECT FROM public.shipping_voucher_order_allocations a WHERE a.parcel_id=NEW.parcel_id
          AND a.order_id=NEW.order_id AND a.snapshot=NEW.snapshot::jsonb->'shipping_voucher'
    ) THEN RAISE EXCEPTION 'Shipping voucher manifest requires its immutable order link'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_shipping_voucher_release() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE policy_code text;
BEGIN
    SELECT h.code INTO STRICT policy_code FROM public.shipping_voucher_order_allocations a
      JOIN public.shipping_voucher_holds h ON h.id=a.hold_id WHERE a.order_id=NEW.order_id;
    PERFORM pg_advisory_xact_lock(414914059,hashtext(policy_code));
    IF NOT EXISTS (SELECT FROM public.shipping_voucher_order_allocations a JOIN public.orders o ON o.id=a.order_id
        JOIN public.payments p ON p.order_id=o.id JOIN public.seller_orders s ON s.id=a.parcel_id
        WHERE a.order_id=NEW.order_id AND o.status='CANCELLED' AND s.status='CANCELLED'
          AND p.status=o.payment_status AND p.status IN ('CANCELLED','EXPIRED','FAILED','REFUNDED')
          AND NOT EXISTS(SELECT FROM public.seller_settlements st WHERE st.seller_order_id=a.parcel_id)
          AND CASE WHEN p.status='REFUNDED' THEN EXISTS(
              SELECT FROM public.financial_cases c JOIN public.external_refund_verifications v ON v.case_id=c.id
              WHERE c.parcel_id=a.parcel_id AND c.kind='REFUND' AND c.status='APPLIED'
                AND (c.details->>'cancel_unfulfilled')::boolean IS TRUE AND v.payment_id=p.id
                AND v.amount_vnd=p.amount
          ) ELSE NOT EXISTS(
              SELECT FROM public.external_payment_attempts pa JOIN public.external_payment_receipts r ON r.attempt_id=pa.id
              WHERE pa.order_id=o.id
          ) AND NOT EXISTS(
              SELECT FROM public.external_payment_attempts pa WHERE pa.order_id=o.id
                AND pa.status NOT IN ('CANCELLED','EXPIRED','FAILED')
          ) END
          AND NOT EXISTS(SELECT FROM public.external_shipment_events e WHERE e.parcel_id=a.parcel_id AND e.action='HANDOFF')) THEN
        RAISE EXCEPTION 'Shipping voucher release requires verified pre-handoff cancellation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER shipping_voucher_order_attach BEFORE INSERT ON public.shipping_voucher_order_allocations
FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_checkout();
CREATE CONSTRAINT TRIGGER shipping_voucher_order_facts AFTER INSERT ON public.shipping_voucher_order_allocations
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_order_facts();
CREATE CONSTRAINT TRIGGER shipping_voucher_manifest_link AFTER INSERT ON public.external_shipments
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_manifest_link();
CREATE CONSTRAINT TRIGGER shipping_voucher_order_release_guard AFTER INSERT ON public.shipping_voucher_order_releases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_release();
CREATE TRIGGER shipping_voucher_order_immutable BEFORE UPDATE OR DELETE ON public.shipping_voucher_order_allocations
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_order_no_truncate BEFORE TRUNCATE ON public.shipping_voucher_order_allocations
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_release_immutable BEFORE UPDATE OR DELETE ON public.shipping_voucher_order_releases
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_release_no_truncate BEFORE TRUNCATE ON public.shipping_voucher_order_releases
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
REVOKE ALL ON public.shipping_voucher_order_allocations,public.shipping_voucher_order_releases,
  public.shipping_voucher_effective_groups FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.shipping_voucher_order_allocations,public.shipping_voucher_order_releases TO flower_commercial_api;
GRANT SELECT ON public.shipping_voucher_effective_groups TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.verify_shipping_voucher_issuer(), public.verify_shipping_voucher_checkout(),
  public.verify_shipping_voucher_order_facts(), public.verify_shipping_voucher_manifest_link(), public.verify_shipping_voucher_budget(),
  public.verify_shipping_voucher_release() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.shipping_voucher_exposure(text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.shipping_voucher_exposure(text,integer) TO flower_commercial_api;
COMMIT;
