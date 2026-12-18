BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' THEN
        RAISE EXCEPTION 'Carrier voucher stacking migration requires Commercial TEST';
    END IF;
END $$;

CREATE TABLE public.carrier_shop_vouchers (
    order_id integer PRIMARY KEY REFERENCES public.orders(id),
    parcel_id integer NOT NULL UNIQUE REFERENCES public.seller_orders(id),
    voucher_id integer NOT NULL REFERENCES public.vouchers(id),
    platform_voucher_id integer NOT NULL REFERENCES public.vouchers(id),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    terms jsonb NOT NULL CHECK ((
        jsonb_typeof(terms) = 'object' AND terms ?& ARRAY['scope','code','funded_by','refund_budget']
        AND terms->>'scope' = 'SHOP' AND terms->>'funded_by' = 'SELLER'
        AND terms->>'refund_budget' IN ('RETAIN','PRORATE_VERIFIED_LINES')
    ) IS TRUE),
    CHECK (voucher_id <> platform_voucher_id)
);

CREATE TABLE public.carrier_shop_voucher_items (
    order_item_id integer PRIMARY KEY REFERENCES public.order_items(id),
    order_id integer NOT NULL REFERENCES public.carrier_shop_vouchers(order_id),
    cart_item_id integer NOT NULL CHECK (cart_item_id > 0),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    UNIQUE (order_id, cart_item_id)
);
CREATE INDEX carrier_shop_vouchers_voucher ON public.carrier_shop_vouchers(voucher_id);

CREATE TABLE public.carrier_shop_voucher_releases (
    order_id integer PRIMARY KEY REFERENCES public.carrier_shop_vouchers(order_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE public.carrier_shop_voucher_refunds (
    case_id varchar(32) NOT NULL REFERENCES public.financial_cases(id),
    order_item_id integer NOT NULL REFERENCES public.carrier_shop_voucher_items(order_item_id),
    reversed_vnd bigint NOT NULL CHECK (reversed_vnd > 0),
    budget_restored_vnd bigint NOT NULL CHECK (budget_restored_vnd IN (0,reversed_vnd)),
    PRIMARY KEY (case_id,order_item_id)
);
CREATE INDEX carrier_shop_voucher_refunds_item ON public.carrier_shop_voucher_refunds(order_item_id);

CREATE FUNCTION public.guard_carrier_shop_voucher() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_TABLE_NAME='external_shipments' THEN
        IF NOT (NEW.snapshot::jsonb ? 'stacked_shop_voucher') THEN RETURN NEW; END IF;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.carrier_shop_vouchers c
        JOIN public.orders o ON o.id=c.order_id
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id
        JOIN public.seller_orders p ON p.id=c.parcel_id AND p.order_id=o.id
        JOIN public.external_shipments x ON x.parcel_id=p.id AND x.order_id=o.id
        JOIN public.payments payment ON payment.order_id=o.id
        JOIN public.vouchers shop ON shop.id=c.voucher_id AND shop.shop_id=p.shop_id
        JOIN public.vouchers platform ON platform.id=c.platform_voucher_id AND platform.code=o.voucher_code
        JOIN public.voucher_redemptions g ON g.order_id=o.id AND g.voucher_id=platform.id AND g.customer_id=o.customer_id
        WHERE c.order_id=NEW.order_id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
          AND o.delivery_type='EXTERNAL' AND p.fulfillment_method='EXTERNAL'
          AND payment.method='PAYOS' AND payment.amount=o.total_amount
          AND p.subtotal=o.subtotal-o.discount_amount AND p.subtotal+x.freight_vnd=o.total_amount
          AND shop.scope='SHOP' AND platform.scope='PLATFORM' AND c.terms->>'code'=shop.code
          AND (x.snapshot->'stacked_shop_voucher'->>'id')::integer=shop.id
          AND (x.snapshot->'stacked_shop_voucher'->>'discount_vnd')::bigint=c.discount_vnd
          AND g.discount_amount>0
          AND NOT EXISTS (SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>p.id)
          AND NOT EXISTS (SELECT FROM public.voucher_redemptions r
                          WHERE r.order_id=o.id AND r.voucher_id NOT IN (shop.id,platform.id))
          AND NOT EXISTS (SELECT FROM public.carrier_shop_voucher_items detail
                          JOIN public.order_items i ON i.id=detail.order_item_id
                          WHERE detail.order_id=o.id AND (i.order_id<>o.id OR i.shop_id<>p.shop_id OR i.seller_id<>p.seller_id))
          AND (SELECT jsonb_object_agg(detail.cart_item_id,detail.discount_vnd)
               FROM public.carrier_shop_voucher_items detail WHERE detail.order_id=o.id)
              = x.snapshot::jsonb->'stacked_shop_voucher'->'lines'
          AND (SELECT jsonb_object_agg(detail.cart_item_id,detail.order_item_id)
               FROM public.carrier_shop_voucher_items detail WHERE detail.order_id=o.id)
              = x.snapshot::jsonb->'stacked_shop_voucher'->'order_item_ids'
          AND EXISTS (
             SELECT FROM public.order_items i
             LEFT JOIN public.carrier_shop_voucher_items detail ON detail.order_item_id=i.id
             LEFT JOIN public.commercial_voucher_item_funding cf ON cf.order_item_id=i.id
             LEFT JOIN public.commercial_loyalty_item_discount loan ON loan.order_item_id=i.id
             WHERE i.order_id=o.id
             HAVING bool_and(coalesce(cf.voucher_id=platform.id AND cf.seller_vnd=0,true))
                AND sum(i.line_total)=p.subtotal
                AND sum(coalesce(detail.discount_vnd,0))=c.discount_vnd
                AND sum(coalesce(cf.platform_vnd,0))=g.discount_amount
                AND sum(i.line_total+coalesce(detail.discount_vnd,0)+coalesce(cf.platform_vnd,0)+coalesce(loan.discount_vnd,0))=o.subtotal
                AND sum(coalesce(detail.discount_vnd,0)+coalesce(cf.platform_vnd,0)+coalesce(loan.discount_vnd,0))=o.discount_amount
          )
    ) THEN
        RAISE EXCEPTION 'Carrier Shop and platform voucher snapshots do not reconcile' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE CONSTRAINT TRIGGER carrier_shop_voucher_order_proof
AFTER INSERT ON public.carrier_shop_vouchers DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.guard_carrier_shop_voucher();
CREATE CONSTRAINT TRIGGER carrier_shop_voucher_item_proof
AFTER INSERT ON public.carrier_shop_voucher_items DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.guard_carrier_shop_voucher();
CREATE CONSTRAINT TRIGGER carrier_shop_voucher_manifest_proof
AFTER INSERT ON public.external_shipments DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.guard_carrier_shop_voucher();

CREATE FUNCTION public.preserve_carrier_shop_voucher() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Carrier voucher evidence is immutable' USING ERRCODE='check_violation';
END $$;
CREATE TRIGGER carrier_shop_voucher_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.carrier_shop_vouchers
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_carrier_shop_voucher();
CREATE TRIGGER carrier_shop_voucher_items_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.carrier_shop_voucher_items
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_carrier_shop_voucher();
CREATE TRIGGER carrier_shop_voucher_refunds_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.carrier_shop_voucher_refunds
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_carrier_shop_voucher();
CREATE TRIGGER carrier_shop_voucher_releases_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.carrier_shop_voucher_releases
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_carrier_shop_voucher();

CREATE FUNCTION public.guard_carrier_shop_voucher_release() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.carrier_shop_vouchers c JOIN public.orders o ON o.id=c.order_id
        JOIN public.seller_orders p ON p.id=c.parcel_id
        WHERE o.id=NEW.order_id AND o.status='CANCELLED' AND p.status='CANCELLED'
          AND NOT EXISTS (SELECT FROM public.external_shipment_events WHERE parcel_id=p.id AND action='HANDOFF')
    ) THEN
        RAISE EXCEPTION 'Shop voucher release requires an actual pre-handoff cancellation' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER carrier_shop_voucher_release_proof AFTER INSERT ON public.carrier_shop_voucher_releases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_carrier_shop_voucher_release();

CREATE FUNCTION public.record_carrier_shop_voucher_refund() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP='UPDATE' AND OLD.status='APPLIED' THEN RETURN NEW; END IF;
    INSERT INTO public.carrier_shop_voucher_refunds (case_id,order_item_id,reversed_vnd,budget_restored_vnd)
    SELECT NEW.id, detail.order_item_id, amount.reversed,
           CASE WHEN c.terms->>'refund_budget'='PRORATE_VERIFIED_LINES' THEN amount.reversed ELSE 0 END
    FROM public.carrier_shop_vouchers c
    JOIN public.carrier_shop_voucher_items detail ON detail.order_id=c.order_id
    JOIN public.order_items item ON item.id=detail.order_item_id
    LEFT JOIN LATERAL (
        SELECT sum((entry->>'quantity')::numeric) quantity FROM public.financial_cases previous
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(previous.details::jsonb->'unit_allocation','[]')) entry
        WHERE previous.parcel_id=c.parcel_id AND previous.kind='REFUND' AND previous.status='APPLIED'
          AND previous.id<>NEW.id AND entry->>'item_id'=detail.order_item_id::text
    ) prior ON true
    LEFT JOIN LATERAL (
        SELECT (entry->>'quantity')::numeric AS quantity
        FROM jsonb_array_elements(coalesce(NEW.details::jsonb->'unit_allocation','[]')) entry
        WHERE entry->>'item_id'=detail.order_item_id::text
    ) refund ON true
    CROSS JOIN LATERAL (
        SELECT CASE WHEN NEW.details->>'cancel_unfulfilled'='true' THEN detail.discount_vnd
                    ELSE floor(detail.discount_vnd*(coalesce(prior.quantity,0)+coalesce(refund.quantity,0))/item.quantity+0.5)
                       - floor(detail.discount_vnd*coalesce(prior.quantity,0)/item.quantity+0.5) END AS reversed
    ) amount
    WHERE c.parcel_id=NEW.parcel_id AND amount.reversed>0;
    RETURN NEW;
END $$;

CREATE TRIGGER carrier_shop_voucher_applied_refund AFTER INSERT OR UPDATE OF status ON public.financial_cases
FOR EACH ROW WHEN (NEW.kind='REFUND' AND NEW.status='APPLIED') EXECUTE FUNCTION public.record_carrier_shop_voucher_refund();
REVOKE ALL ON FUNCTION public.record_carrier_shop_voucher_refund() FROM PUBLIC;

GRANT SELECT, INSERT ON public.carrier_shop_vouchers, public.carrier_shop_voucher_items,
                       public.carrier_shop_voucher_releases TO flower_commercial_api;
GRANT SELECT ON public.carrier_shop_voucher_refunds TO flower_commercial_api;

COMMIT;
