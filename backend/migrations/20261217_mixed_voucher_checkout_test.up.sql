-- Additive Commercial TEST rehearsal. Existing voucher records are untouched.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1718);

DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Mixed voucher checkout requires a TEST database';
    END IF;
END $$;

CREATE TABLE public.mixed_voucher_plans (
    id uuid PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    voucher_id integer NOT NULL REFERENCES public.vouchers(id) ON DELETE RESTRICT,
    request_hash char(64) NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    policy_hash char(64) NOT NULL CHECK (policy_hash ~ '^[0-9a-f]{64}$'),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at)
);
CREATE INDEX mixed_voucher_plans_by_voucher ON public.mixed_voucher_plans (voucher_id, customer_id);

CREATE TABLE public.mixed_voucher_groups (
    plan_id uuid NOT NULL REFERENCES public.mixed_voucher_plans(id) ON DELETE RESTRICT,
    shop_id integer NOT NULL REFERENCES public.shops(id) ON DELETE RESTRICT,
    fulfillment text NOT NULL CHECK (fulfillment IN ('EXTERNAL', 'INTERNAL')),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    cart_snapshot jsonb NOT NULL CHECK (jsonb_typeof(cart_snapshot) = 'array'
                                      AND jsonb_array_length(cart_snapshot) BETWEEN 1 AND 100),
    PRIMARY KEY (plan_id, shop_id, fulfillment)
);

CREATE TABLE public.mixed_voucher_orders (
    plan_id uuid NOT NULL,
    shop_id integer NOT NULL,
    fulfillment text NOT NULL,
    order_id integer NOT NULL UNIQUE REFERENCES public.orders(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (plan_id, shop_id, fulfillment),
    FOREIGN KEY (plan_id, shop_id, fulfillment)
        REFERENCES public.mixed_voucher_groups(plan_id, shop_id, fulfillment) ON DELETE RESTRICT
);

CREATE TABLE public.mixed_voucher_cancellations (
    plan_id uuid NOT NULL,
    shop_id integer NOT NULL,
    fulfillment text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (plan_id, shop_id, fulfillment),
    FOREIGN KEY (plan_id, shop_id, fulfillment)
        REFERENCES public.mixed_voucher_groups(plan_id, shop_id, fulfillment) ON DELETE RESTRICT
);

CREATE TABLE public.mixed_voucher_closed_requests (
    customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    plan_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (customer_id, plan_id)
);

CREATE FUNCTION public.protect_mixed_voucher_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    RAISE EXCEPTION 'Mixed voucher history is append-only';
END $$;

CREATE FUNCTION public.verify_mixed_voucher_totals() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE target uuid;
BEGIN
    IF TG_TABLE_NAME = 'mixed_voucher_plans' THEN target := NEW.id;
    ELSE target := NEW.plan_id; END IF;
    IF NOT EXISTS (
        SELECT FROM public.mixed_voucher_plans p JOIN public.vouchers v ON v.id=p.voucher_id
        JOIN public.mixed_voucher_groups g ON g.plan_id=p.id WHERE p.id=target AND v.scope='PLATFORM'
        GROUP BY p.discount_vnd HAVING sum(g.discount_vnd)=p.discount_vnd
    ) OR EXISTS (
        SELECT FROM public.mixed_voucher_groups g LEFT JOIN LATERAL (
            SELECT count(DISTINCT line->>'id') AS unique_lines,
                   sum((line->>'discount_vnd')::bigint) AS discount,
                   bool_and(jsonb_typeof(line->'eligible')='boolean' AND
                     (line->>'discount_vnd')::bigint BETWEEN 0 AND (line->>'gross_vnd')::bigint
                     AND ((line->>'discount_vnd')::bigint = 0 OR (line->>'eligible')::boolean)) valid
            FROM jsonb_array_elements(g.cart_snapshot) line
        ) totals ON true WHERE g.plan_id=target AND (
             totals.unique_lines <> jsonb_array_length(g.cart_snapshot) OR
             totals.discount IS DISTINCT FROM g.discount_vnd OR totals.valid IS DISTINCT FROM true)
    ) THEN RAISE EXCEPTION 'Mixed voucher plan totals or scope do not reconcile'; END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_mixed_voucher_order() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.mixed_voucher_plans p JOIN public.mixed_voucher_groups g ON g.plan_id=p.id
        JOIN public.orders o ON o.id=NEW.order_id AND o.customer_id=p.customer_id
        JOIN public.vouchers v ON v.id=p.voucher_id AND v.code=o.voucher_code
        JOIN public.seller_orders s ON s.order_id=o.id AND s.shop_id=g.shop_id
        JOIN public.payments payment ON payment.order_id=o.id
        WHERE p.id=NEW.plan_id AND g.shop_id=NEW.shop_id AND g.fulfillment=NEW.fulfillment
          AND p.expires_at>NEW.created_at
          AND (o.delivery_type='EXTERNAL')=(g.fulfillment='EXTERNAL')
          AND (g.fulfillment <> 'EXTERNAL' OR payment.method='PAYOS')
          AND payment.amount=o.total_amount AND o.discount_amount>=g.discount_vnd
          AND NOT EXISTS (SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.shop_id<>g.shop_id)
          AND NOT EXISTS (
              SELECT FROM public.order_items i LEFT JOIN public.commercial_voucher_item_funding f ON f.order_item_id=i.id
              WHERE i.order_id=o.id AND (i.shop_id<>g.shop_id OR (f.order_item_id IS NOT NULL AND
                   (f.voucher_id<>p.voucher_id OR f.seller_vnd<>0))))
          AND NOT EXISTS (
              WITH wanted AS (
                  SELECT (item->>'product_id')::integer, (item->>'variant_id')::integer,
                      (item->>'quantity')::integer, (item->>'gross_vnd')::numeric, (item->>'discount_vnd')::bigint
                  FROM jsonb_array_elements(g.cart_snapshot) item
              ), actual AS (
                  SELECT i.product_id, i.variant_id, i.quantity,
                      i.line_total+coalesce(f.discount_vnd,0)+coalesce(l.discount_vnd,0), coalesce(f.discount_vnd,0)
                  FROM public.order_items i
                  LEFT JOIN public.commercial_voucher_item_funding f ON f.order_item_id=i.id
                  LEFT JOIN public.commercial_loyalty_item_discount l ON l.order_item_id=i.id
                  WHERE i.order_id=o.id
              )
              (SELECT * FROM wanted EXCEPT ALL SELECT * FROM actual)
              UNION ALL (SELECT * FROM actual EXCEPT ALL SELECT * FROM wanted)
          )
          AND g.discount_vnd=(SELECT sum(f.platform_vnd) FROM public.commercial_voucher_item_funding f
              JOIN public.order_items i ON i.id=f.order_item_id
              WHERE f.voucher_id=p.voucher_id AND f.seller_vnd=0 AND i.order_id=o.id AND i.shop_id=g.shop_id)
    ) OR EXISTS (SELECT FROM public.mixed_voucher_cancellations c
                 WHERE (c.plan_id,c.shop_id,c.fulfillment)=(NEW.plan_id,NEW.shop_id,NEW.fulfillment)) THEN
        RAISE EXCEPTION 'Mixed voucher order proof does not reconcile';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.verify_mixed_voucher_cancellation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF EXISTS (SELECT FROM public.mixed_voucher_orders a JOIN public.orders o ON o.id=a.order_id
               WHERE (a.plan_id,a.shop_id,a.fulfillment)=(NEW.plan_id,NEW.shop_id,NEW.fulfillment)
                 AND o.status IS DISTINCT FROM 'CANCELLED') THEN
        RAISE EXCEPTION 'Mixed voucher order cancellation requires a cancelled order';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.lock_mixed_voucher_lifecycle() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE expiry timestamptz;
BEGIN
    SELECT p.expires_at INTO expiry FROM public.mixed_voucher_plans p
    JOIN public.vouchers v ON v.id=p.voucher_id WHERE p.id=NEW.plan_id FOR UPDATE OF v;
    NEW.created_at := clock_timestamp();
    IF TG_TABLE_NAME='mixed_voucher_orders' AND NEW.created_at>=expiry THEN
        RAISE EXCEPTION 'Mixed voucher order exceeded lease time'
            USING ERRCODE='23514', CONSTRAINT='mixed_voucher_attached_before_expiry';
    END IF;
    RETURN NEW;
END $$;

CREATE CONSTRAINT TRIGGER mixed_voucher_plan_totals AFTER INSERT ON public.mixed_voucher_plans
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_mixed_voucher_totals();
CREATE CONSTRAINT TRIGGER mixed_voucher_group_totals AFTER INSERT ON public.mixed_voucher_groups
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_mixed_voucher_totals();
CREATE CONSTRAINT TRIGGER mixed_voucher_order_proof AFTER INSERT ON public.mixed_voucher_orders
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_mixed_voucher_order();
CREATE CONSTRAINT TRIGGER mixed_voucher_cancel_proof AFTER INSERT ON public.mixed_voucher_cancellations
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.verify_mixed_voucher_cancellation();
CREATE TRIGGER mixed_voucher_lifecycle_lock BEFORE INSERT ON public.mixed_voucher_orders
FOR EACH ROW EXECUTE FUNCTION public.lock_mixed_voucher_lifecycle();
CREATE TRIGGER mixed_voucher_lifecycle_lock BEFORE INSERT ON public.mixed_voucher_cancellations
FOR EACH ROW EXECUTE FUNCTION public.lock_mixed_voucher_lifecycle();

CREATE TRIGGER mixed_voucher_history_guard BEFORE UPDATE OR DELETE ON public.mixed_voucher_plans
FOR EACH ROW EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_history_guard BEFORE UPDATE OR DELETE ON public.mixed_voucher_groups
FOR EACH ROW EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_history_guard BEFORE UPDATE OR DELETE ON public.mixed_voucher_orders
FOR EACH ROW EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_history_guard BEFORE UPDATE OR DELETE ON public.mixed_voucher_cancellations
FOR EACH ROW EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_history_guard BEFORE UPDATE OR DELETE ON public.mixed_voucher_closed_requests
FOR EACH ROW EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_truncate_guard BEFORE TRUNCATE ON public.mixed_voucher_plans
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_truncate_guard BEFORE TRUNCATE ON public.mixed_voucher_groups
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_truncate_guard BEFORE TRUNCATE ON public.mixed_voucher_orders
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_truncate_guard BEFORE TRUNCATE ON public.mixed_voucher_cancellations
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_mixed_voucher_history();
CREATE TRIGGER mixed_voucher_truncate_guard BEFORE TRUNCATE ON public.mixed_voucher_closed_requests
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_mixed_voucher_history();

REVOKE ALL ON public.mixed_voucher_plans, public.mixed_voucher_groups, public.mixed_voucher_orders,
    public.mixed_voucher_cancellations, public.mixed_voucher_closed_requests FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.mixed_voucher_plans, public.mixed_voucher_groups, public.mixed_voucher_orders,
    public.mixed_voucher_cancellations, public.mixed_voucher_closed_requests TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_mixed_voucher_history(), public.verify_mixed_voucher_totals(),
    public.verify_mixed_voucher_order(), public.verify_mixed_voucher_cancellation(), public.lock_mixed_voucher_lifecycle() FROM PUBLIC;
COMMIT;
