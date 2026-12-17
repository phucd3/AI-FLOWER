-- Immutable policy fixture for Commercial TEST quote preview.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1719);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Shipping voucher preview requires a TEST database';
    END IF;
END $$;

CREATE TABLE public.shipping_voucher_preview_policies (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z0-9][A-Z0-9_-]{2,39}$'),
    version text NOT NULL CHECK (version ~ '^[a-z0-9-]{1,40}$'),
    funding_source text NOT NULL CHECK (funding_source IN ('PLATFORM_FUNDED', 'SELLER_FUNDED')),
    fulfillment text[] NOT NULL CHECK (fulfillment IN (ARRAY['INTERNAL'], ARRAY['EXTERNAL'], ARRAY['EXTERNAL','INTERNAL'])),
    shop_id integer REFERENCES public.shops(id) ON DELETE RESTRICT,
    customer_id integer REFERENCES public.users(id) ON DELETE RESTRICT,
    destination_codes text[] NOT NULL DEFAULT '{}',
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    min_subtotal_vnd bigint NOT NULL DEFAULT 0 CHECK (min_subtotal_vnd BETWEEN 0 AND 9999999999),
    max_discount_vnd bigint CHECK (max_discount_vnd BETWEEN 1 AND 9999999999),
    fixed_vnd bigint CHECK (fixed_vnd BETWEEN 1 AND 9999999999),
    percentage_bps integer CHECK (percentage_bps BETWEEN 1 AND 10000),
    usage_limit integer NOT NULL DEFAULT 100 CHECK (usage_limit > 0),
    per_customer_limit integer NOT NULL DEFAULT 1 CHECK (per_customer_limit > 0),
    CHECK ((fixed_vnd IS NULL) <> (percentage_bps IS NULL)),
    CHECK (funding_source <> 'SELLER_FUNDED' OR shop_id IS NOT NULL)
);

CREATE FUNCTION public.protect_shipping_voucher_preview_policy() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    RAISE EXCEPTION 'Shipping voucher policy is append-only';
END $$;
CREATE TRIGGER shipping_voucher_policy_immutable BEFORE UPDATE OR DELETE ON public.shipping_voucher_preview_policies
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_policy_no_truncate BEFORE TRUNCATE ON public.shipping_voucher_preview_policies
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();

CREATE TABLE public.shipping_voucher_holds (
    id uuid PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    code text NOT NULL REFERENCES public.shipping_voucher_preview_policies(code) ON DELETE RESTRICT,
    request_hash text NOT NULL CHECK (request_hash ~ '^[a-f0-9]{64}$'),
    allocation jsonb NOT NULL CHECK (jsonb_typeof(allocation) = 'array' AND jsonb_array_length(allocation) BETWEEN 1 AND 20),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at)
);
CREATE INDEX shipping_voucher_holds_by_code ON public.shipping_voucher_holds (code, expires_at);

CREATE TABLE public.shipping_voucher_closed_requests (
    customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    hold_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (customer_id, hold_id)
);

CREATE FUNCTION public.verify_shipping_voucher_hold() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    policy public.shipping_voucher_preview_policies;
    active_global bigint;
    active_customer bigint;
    snapshots bigint;
    unique_groups bigint;
    allocated_vnd numeric;
    valid boolean;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Shipping voucher quota requires READ COMMITTED';
    END IF;
    PERFORM pg_advisory_xact_lock(414914059, hashtext(NEW.code));
    SELECT * INTO STRICT policy FROM public.shipping_voucher_preview_policies WHERE code=NEW.code;
    NEW.created_at := clock_timestamp();
    IF NEW.created_at < policy.starts_at OR NEW.created_at >= policy.ends_at
       OR NEW.expires_at > least(policy.ends_at, NEW.created_at + interval '30 minutes')
       OR NEW.expires_at <= NEW.created_at
       OR (policy.customer_id IS NOT NULL AND policy.customer_id <> NEW.customer_id)
       OR EXISTS (SELECT FROM public.shipping_voucher_closed_requests c WHERE c.customer_id=NEW.customer_id AND c.hold_id=NEW.id) THEN
        RAISE EXCEPTION 'Shipping voucher hold cannot be recorded';
    END IF;
    SELECT count(*), count(*) FILTER (WHERE h.customer_id=NEW.customer_id)
    INTO active_global, active_customer FROM public.shipping_voucher_holds h
    LEFT JOIN public.shipping_voucher_closed_requests c ON (h.customer_id,h.id)=(c.customer_id,c.hold_id)
    WHERE h.code=NEW.code AND h.expires_at>NEW.created_at AND c.hold_id IS NULL;
    IF active_global >= policy.usage_limit OR active_customer >= policy.per_customer_limit THEN
        RAISE EXCEPTION 'Shipping voucher hold quota exhausted';
    END IF;
    SELECT count(*), count(DISTINCT (s.shop_id,s.fulfillment)), sum(s.shipping_discount_vnd), bool_and(coalesce(
           s.policy_version=policy.version AND s.funding_source=policy.funding_source
           AND s.shop_id IS NOT NULL AND s.fulfillment=ANY(policy.fulfillment)
           AND (policy.shop_id IS NULL OR s.shop_id=policy.shop_id)
           AND s.destination ~ '^[0-9]{2}$' AND (cardinality(policy.destination_codes)=0 OR s.destination=ANY(policy.destination_codes))
           AND s.shipping_discount_vnd BETWEEN 1 AND s.original_shipping_vnd
           AND s.original_shipping_vnd <= 9999999999
           AND s.customer_shipping_vnd=s.original_shipping_vnd-s.shipping_discount_vnd
           AND s.platform_funded_vnd=CASE WHEN policy.funding_source='PLATFORM_FUNDED' THEN s.shipping_discount_vnd ELSE 0 END
           AND s.seller_funded_vnd=s.shipping_discount_vnd-s.platform_funded_vnd
           AND s.seller_freight_entitlement_vnd=CASE WHEN s.fulfillment='EXTERNAL' THEN s.customer_shipping_vnd+s.platform_funded_vnd ELSE 0 END
           AND s.driver_entitlement_vnd BETWEEN 0 AND CASE WHEN s.fulfillment='INTERNAL' THEN s.original_shipping_vnd ELSE 0 END
           AND jsonb_array_length(s.cart_item_ids) BETWEEN 1 AND 100, false))
    INTO snapshots, unique_groups, allocated_vnd, valid
    FROM jsonb_to_recordset(NEW.allocation) AS s(shop_id integer, fulfillment text, destination text,
        policy_version text, funding_source text, original_shipping_vnd bigint, shipping_discount_vnd bigint,
        customer_shipping_vnd bigint, platform_funded_vnd bigint, seller_funded_vnd bigint,
        seller_freight_entitlement_vnd bigint, driver_entitlement_vnd bigint, cart_item_ids jsonb);
    IF NOT coalesce(valid,false) OR snapshots<>unique_groups OR allocated_vnd IS DISTINCT FROM NEW.discount_vnd
       OR (policy.max_discount_vnd IS NOT NULL AND NEW.discount_vnd>policy.max_discount_vnd)
       OR (policy.fixed_vnd IS NOT NULL AND NEW.discount_vnd>policy.fixed_vnd) THEN
        RAISE EXCEPTION 'Shipping voucher allocation does not reconcile';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER shipping_voucher_hold_guard BEFORE INSERT ON public.shipping_voucher_holds
FOR EACH ROW EXECUTE FUNCTION public.verify_shipping_voucher_hold();

CREATE TRIGGER shipping_voucher_hold_immutable BEFORE UPDATE OR DELETE ON public.shipping_voucher_holds
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_hold_no_truncate BEFORE TRUNCATE ON public.shipping_voucher_holds
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_stop_immutable BEFORE UPDATE OR DELETE ON public.shipping_voucher_closed_requests
FOR EACH ROW EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();
CREATE TRIGGER shipping_voucher_stop_no_truncate BEFORE TRUNCATE ON public.shipping_voucher_closed_requests
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_shipping_voucher_preview_policy();

REVOKE ALL ON public.shipping_voucher_preview_policies, public.shipping_voucher_holds,
    public.shipping_voucher_closed_requests FROM PUBLIC, flower_commercial_api;
GRANT SELECT ON public.shipping_voucher_preview_policies TO flower_commercial_api;
GRANT SELECT, INSERT ON public.shipping_voucher_holds, public.shipping_voucher_closed_requests TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_shipping_voucher_preview_policy(), public.verify_shipping_voucher_hold() FROM PUBLIC;
COMMIT;
