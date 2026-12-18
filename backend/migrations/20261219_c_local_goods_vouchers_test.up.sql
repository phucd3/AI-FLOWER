BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' THEN
        RAISE EXCEPTION 'Domestic voucher stacking requires Commercial TEST';
    END IF;
END $$;

CREATE TABLE public.local_shop_vouchers (
    order_id integer PRIMARY KEY REFERENCES public.orders(id),
    parcel_id integer NOT NULL UNIQUE REFERENCES public.seller_orders(id),
    voucher_id integer NOT NULL REFERENCES public.vouchers(id),
    platform_voucher_id integer NOT NULL REFERENCES public.vouchers(id),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    terms jsonb NOT NULL CHECK ((
        jsonb_typeof(terms)='object' AND terms ?& ARRAY['scope','code','funded_by','refund_budget']
        AND terms->>'scope'='SHOP' AND terms->>'funded_by'='SELLER'
        AND terms->>'refund_budget' IN ('RETAIN','PRORATE_VERIFIED_LINES')
    ) IS TRUE),
    CHECK (voucher_id<>platform_voucher_id)
);
CREATE INDEX local_shop_vouchers_voucher ON public.local_shop_vouchers(voucher_id);

CREATE TABLE public.local_shop_voucher_items (
    order_item_id integer PRIMARY KEY REFERENCES public.order_items(id),
    order_id integer NOT NULL REFERENCES public.local_shop_vouchers(order_id),
    cart_item_id integer NOT NULL CHECK (cart_item_id>0),
    discount_vnd bigint NOT NULL CHECK (discount_vnd>0),
    UNIQUE (order_id, cart_item_id)
);

CREATE TABLE public.local_shop_voucher_releases (
    order_id integer PRIMARY KEY REFERENCES public.local_shop_vouchers(order_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE public.local_shop_voucher_adjustments (
    case_id varchar(32) NOT NULL REFERENCES public.financial_cases(id),
    order_item_id integer NOT NULL REFERENCES public.local_shop_voucher_items(order_item_id),
    reversed_vnd bigint NOT NULL CHECK (reversed_vnd>0),
    budget_vnd bigint NOT NULL CHECK (budget_vnd IN (0,reversed_vnd)),
    PRIMARY KEY (case_id,order_item_id)
);
CREATE INDEX local_shop_voucher_adjustments_item ON public.local_shop_voucher_adjustments(order_item_id);

CREATE FUNCTION public.guard_local_shop_voucher() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.local_shop_vouchers c
        JOIN public.orders o ON o.id=c.order_id
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id
        JOIN public.seller_orders p ON p.id=c.parcel_id AND p.order_id=o.id
        JOIN public.deliveries d ON d.seller_order_id=p.id
        JOIN public.local_shipping_voucher_allocations f ON f.parcel_id=p.id AND f.order_id=o.id
        JOIN public.payments payment ON payment.order_id=o.id
        JOIN public.vouchers shop ON shop.id=c.voucher_id AND shop.shop_id=p.shop_id
        JOIN public.vouchers platform ON platform.id=c.platform_voucher_id AND platform.code=o.voucher_code
        JOIN public.voucher_redemptions g ON g.order_id=o.id AND g.voucher_id=platform.id AND g.customer_id=o.customer_id
        WHERE c.order_id=NEW.order_id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
          AND o.delivery_type IN ('STANDARD','SCHEDULED','FAST','EXPRESS') AND p.fulfillment_method='INTERNAL'
          AND payment.method='COD' AND payment.amount=o.total_amount
          AND p.subtotal>0 AND p.subtotal=o.subtotal-o.discount_amount AND p.subtotal+d.delivery_fee=o.total_amount
          AND shop.scope='SHOP' AND platform.scope='PLATFORM' AND c.terms->>'code'=shop.code AND g.discount_amount>0
          AND NOT EXISTS (SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>p.id)
          AND NOT EXISTS (
              SELECT FROM public.local_shop_voucher_items detail JOIN public.order_items i ON i.id=detail.order_item_id
              WHERE detail.order_id=o.id AND (i.order_id<>o.id OR i.shop_id<>p.shop_id OR i.seller_id<>p.seller_id)
          )
          AND EXISTS (
              SELECT FROM public.order_items i
              LEFT JOIN public.local_shop_voucher_items detail ON detail.order_item_id=i.id
              LEFT JOIN public.commercial_voucher_item_funding cf ON cf.order_item_id=i.id
              WHERE i.order_id=o.id
              HAVING bool_and(coalesce(cf.voucher_id=platform.id AND cf.seller_vnd=0,true))
                 AND sum(i.line_total)=p.subtotal
                 AND sum(coalesce(detail.discount_vnd,0))=c.discount_vnd
                 AND sum(coalesce(cf.platform_vnd,0))=g.discount_amount
                 AND c.discount_vnd+g.discount_amount=o.discount_amount
          )
    ) THEN
        RAISE EXCEPTION 'Domestic Shop and platform voucher snapshots do not reconcile' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE CONSTRAINT TRIGGER local_shop_voucher_order_proof AFTER INSERT ON public.local_shop_vouchers
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_local_shop_voucher();
CREATE CONSTRAINT TRIGGER local_shop_voucher_item_proof AFTER INSERT ON public.local_shop_voucher_items
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_local_shop_voucher();

CREATE FUNCTION public.preserve_local_shop_voucher() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Domestic goods voucher evidence is immutable' USING ERRCODE='check_violation';
END $$;
CREATE TRIGGER local_shop_vouchers_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shop_vouchers
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_local_shop_voucher();
CREATE TRIGGER local_shop_voucher_items_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shop_voucher_items
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_local_shop_voucher();
CREATE TRIGGER local_shop_voucher_releases_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shop_voucher_releases
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_local_shop_voucher();
CREATE TRIGGER local_shop_voucher_adjustments_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shop_voucher_adjustments
FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_local_shop_voucher();

CREATE FUNCTION public.guard_local_shop_voucher_release() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.local_shop_vouchers c JOIN public.orders o ON o.id=c.order_id
        JOIN public.seller_orders p ON p.id=c.parcel_id JOIN public.deliveries d ON d.seller_order_id=p.id
        WHERE o.id=NEW.order_id AND o.status='CANCELLED' AND p.status='CANCELLED'
          AND NOT EXISTS (SELECT FROM public.delivery_jobs j WHERE j.delivery_id=d.id AND j.picked_up_at IS NOT NULL)
    ) THEN
        RAISE EXCEPTION 'Domestic Shop voucher release requires cancellation before pickup' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER local_shop_voucher_release_proof AFTER INSERT ON public.local_shop_voucher_releases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_local_shop_voucher_release();

CREATE FUNCTION public.record_local_shop_voucher_refund() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP='UPDATE' AND OLD.status='APPLIED' THEN RETURN NEW; END IF;
    INSERT INTO public.local_shop_voucher_adjustments(case_id,order_item_id,reversed_vnd,budget_vnd)
    SELECT NEW.id, detail.order_item_id, change.amount,
           CASE WHEN stack.terms->>'refund_budget'='PRORATE_VERIFIED_LINES' THEN change.amount ELSE 0 END
    FROM public.local_shop_vouchers stack
    JOIN public.local_shop_voucher_items detail USING (order_id)
    JOIN public.order_items item ON item.id=detail.order_item_id
    JOIN public.commercial_voucher_funding_refunds r ON r.order_item_id=item.id AND r.case_id=NEW.id
    CROSS JOIN LATERAL (
        SELECT coalesce(sum(adj.reversed_vnd),0) AS reversed,
               coalesce(sum(prior.goods_vnd),0) AS refunded
        FROM public.commercial_voucher_funding_refunds prior
        JOIN public.financial_cases c ON c.id=prior.case_id AND c.status='APPLIED'
        LEFT JOIN public.local_shop_voucher_adjustments adj ON adj.case_id=c.id AND adj.order_item_id=prior.order_item_id
        WHERE prior.order_item_id=item.id AND prior.case_id<>NEW.id
    ) previous
    CROSS JOIN LATERAL (
        SELECT CASE WHEN item.line_total=0 AND EXISTS (
                 SELECT FROM jsonb_array_elements(coalesce(NEW.details::jsonb->'refund_lines','[]')) line
                 WHERE line->>'item_id'=item.id::text AND line->>'quantity'=item.quantity::text
               ) THEN detail.discount_vnd-previous.reversed
               ELSE round(detail.discount_vnd*(previous.refunded+r.goods_vnd)/nullif(item.line_total,0))
                    - previous.reversed END AS amount
    ) change
    WHERE stack.parcel_id=NEW.parcel_id AND change.amount>0;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.record_local_shop_voucher_refund() FROM PUBLIC;
CREATE TRIGGER local_shop_voucher_applied_refund AFTER INSERT OR UPDATE OF status ON public.financial_cases
FOR EACH ROW WHEN (NEW.kind='REFUND' AND NEW.status='APPLIED') EXECUTE FUNCTION public.record_local_shop_voucher_refund();

GRANT SELECT, INSERT ON public.local_shop_vouchers, public.local_shop_voucher_items, public.local_shop_voucher_releases
TO flower_commercial_api;
GRANT SELECT ON public.local_shop_voucher_adjustments TO flower_commercial_api;

COMMIT;
