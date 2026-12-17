BEGIN;

ALTER TABLE public.commercial_voucher_terms
    ADD COLUMN IF NOT EXISTS allow_partial_discount boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS public.commercial_order_minimum_payable (
    order_id integer PRIMARY KEY REFERENCES public.orders(id),
    policy_version text NOT NULL,
    minimum_vnd bigint NOT NULL CHECK (minimum_vnd >= 1000),
    payment_method text NOT NULL CHECK (payment_method IN ('COD', 'PAYOS', 'WALLET')),
    payable_vnd bigint NOT NULL CHECK (payable_vnd >= minimum_vnd),
    goods_discount_vnd bigint NOT NULL CHECK (goods_discount_vnd >= 0),
    loyalty_discount_vnd bigint NOT NULL CHECK (loyalty_discount_vnd >= 0),
    net_freight_vnd bigint NOT NULL CHECK (net_freight_vnd >= 0),
    voucher_adjusted boolean NOT NULL
);

CREATE OR REPLACE FUNCTION public.verify_commercial_order_minimum_payable()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.commercial_order_minimum_payable AS policy
        JOIN public.orders AS customer_order ON customer_order.id = policy.order_id
        JOIN public.payments AS payment ON payment.order_id = policy.order_id
        WHERE policy.order_id = NEW.order_id
          AND policy.payable_vnd = customer_order.total_amount
          AND policy.payable_vnd = payment.amount
          AND policy.payment_method = payment.method
          AND policy.net_freight_vnd = customer_order.delivery_fee
          AND policy.goods_discount_vnd + policy.loyalty_discount_vnd = customer_order.discount_amount
          AND policy.payable_vnd = customer_order.subtotal - customer_order.discount_amount + customer_order.delivery_fee
    ) THEN
        RAISE EXCEPTION 'Commercial order requires a matching minimum payable snapshot and payment'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS commercial_order_minimum_payable_insert ON public.commercial_order_origin;
CREATE CONSTRAINT TRIGGER commercial_order_minimum_payable_insert
    AFTER INSERT ON public.commercial_order_origin DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.verify_commercial_order_minimum_payable();

CREATE OR REPLACE FUNCTION public.preserve_commercial_order_minimum_payable()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Commercial minimum payable snapshot is immutable' USING ERRCODE = 'check_violation';
END;
$$;
DROP TRIGGER IF EXISTS commercial_order_minimum_payable_immutable ON public.commercial_order_minimum_payable;
CREATE TRIGGER commercial_order_minimum_payable_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.commercial_order_minimum_payable
    FOR EACH STATEMENT EXECUTE FUNCTION public.preserve_commercial_order_minimum_payable();

GRANT SELECT, INSERT ON public.commercial_order_minimum_payable TO flower_commercial_api;

COMMIT;
