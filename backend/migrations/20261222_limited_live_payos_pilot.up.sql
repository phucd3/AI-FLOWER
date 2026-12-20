BEGIN;

CREATE TABLE IF NOT EXISTS public.limited_live_payos_pilot (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    order_id integer NOT NULL UNIQUE REFERENCES public.orders(id) ON DELETE RESTRICT,
    customer_id integer NOT NULL CHECK (customer_id > 0),
    sku_id integer NOT NULL CHECK (sku_id > 0),
    watermark_order_id integer NOT NULL CHECK (watermark_order_id >= 0 AND order_id > watermark_order_id),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE OR REPLACE FUNCTION public.reject_limited_live_payos_pilot_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'LIMITED_LIVE_PAYOS_PILOT_HISTORY_IMMUTABLE' USING ERRCODE = '23514';
END;
$$;

DROP TRIGGER IF EXISTS limited_live_payos_pilot_immutable ON public.limited_live_payos_pilot;
CREATE TRIGGER limited_live_payos_pilot_immutable
BEFORE UPDATE OR DELETE OR TRUNCATE ON public.limited_live_payos_pilot
FOR EACH STATEMENT EXECUTE FUNCTION public.reject_limited_live_payos_pilot_change();

REVOKE ALL ON public.limited_live_payos_pilot FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.limited_live_payos_pilot TO flower_commercial_api;

COMMIT;
