BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1520);
ALTER TABLE public.product_variants ADD COLUMN IF NOT EXISTS shipping_method varchar(20) NOT NULL DEFAULT 'INTERNAL';
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS fulfillment_method varchar(20) NOT NULL DEFAULT 'INTERNAL';
CREATE TABLE IF NOT EXISTS public.external_shipments (
	parcel_id INTEGER NOT NULL,
	order_id INTEGER NOT NULL,
	tariff_id VARCHAR(32) NOT NULL,
	quote_id VARCHAR(32) NOT NULL,
	snapshot_hash VARCHAR(64) NOT NULL,
	snapshot JSON NOT NULL,
	freight_vnd INTEGER NOT NULL,
	dispatch_date DATE NOT NULL,
	arrives_from DATE NOT NULL,
	arrives_to DATE NOT NULL,
	payment_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (parcel_id),
	CONSTRAINT ck_external_shipment_freight CHECK (freight_vnd BETWEEN 0 AND 100000000),
	CONSTRAINT ck_external_shipment_dates CHECK (arrives_to>=arrives_from AND arrives_from>dispatch_date),
	FOREIGN KEY(parcel_id) REFERENCES seller_orders (id),
	FOREIGN KEY(order_id) REFERENCES orders (id),
	FOREIGN KEY(tariff_id) REFERENCES external_shipping_tariffs (id)
);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.product_variants'::regclass AND conname='ck_variant_shipping_method') THEN
  ALTER TABLE public.product_variants ADD CONSTRAINT ck_variant_shipping_method CHECK(shipping_method IN ('INTERNAL','EXTERNAL','BOTH'));
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.seller_orders'::regclass AND conname='ck_parcel_fulfillment_method') THEN
  ALTER TABLE public.seller_orders ADD CONSTRAINT ck_parcel_fulfillment_method CHECK(fulfillment_method IN ('INTERNAL','EXTERNAL'));
 END IF;
END $$;
CREATE OR REPLACE FUNCTION public.protect_external_shipment() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP!='INSERT' THEN RAISE EXCEPTION 'External checkout snapshot is immutable'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.seller_orders s JOIN public.orders o ON o.id=s.order_id
   JOIN public.payments p ON p.order_id=o.id JOIN public.commercial_order_origin origin ON origin.order_id=o.id
   WHERE s.id=NEW.parcel_id AND s.order_id=NEW.order_id AND s.fulfillment_method='EXTERNAL' AND o.delivery_type='EXTERNAL'
     AND origin.data_mode='TEST' AND origin.source='TEST' AND p.method='PAYOS' AND p.status='PENDING'
     AND o.status='PENDING_PAYMENT' AND s.status='PENDING'
     AND EXISTS(SELECT 1 FROM public.external_shipping_tariffs t WHERE t.id=NEW.tariff_id AND t.shop_id=s.shop_id
       AND NEW.snapshot->'tariff'->>'carrier'=t.carrier AND NEW.snapshot->'tariff'->>'service'=t.service
       AND NEW.snapshot->'tariff'->>'region_version'=t.region_version
       AND NEW.snapshot->'tariff'->>'origin_code'=t.origin_code AND NEW.snapshot->'tariff'->>'destination_code'=t.destination_code
       AND (NEW.snapshot->'tariff'->>'eta_min_days')::integer=t.eta_min_days AND (NEW.snapshot->'tariff'->>'eta_max_days')::integer=t.eta_max_days
       AND (NEW.snapshot->'tariff'->>'divisor')::integer=t.divisor AND (NEW.snapshot->'tariff'->>'included_g')::integer=t.included_g
       AND (NEW.snapshot->'tariff'->>'step_g')::integer=t.step_g AND (NEW.snapshot->'tariff'->>'max_billable_g')::integer=t.max_billable_g
       AND (NEW.snapshot->'tariff'->>'max_length_mm')::integer=t.max_length_mm
       AND (NEW.snapshot->'tariff'->>'max_width_mm')::integer=t.max_width_mm AND (NEW.snapshot->'tariff'->>'max_height_mm')::integer=t.max_height_mm
       AND (NEW.snapshot->'tariff'->>'base_fee_vnd')::integer=t.base_fee_vnd AND (NEW.snapshot->'tariff'->>'step_fee_vnd')::integer=t.step_fee_vnd)
     AND NOT EXISTS(SELECT 1 FROM public.deliveries d WHERE d.seller_order_id=s.id))
 OR NEW.snapshot_hash !~ '^[0-9a-f]{64}$' OR NEW.quote_id !~ '^[0-9a-f]{32}$'
 OR NEW.snapshot->'tariff'->>'id' IS DISTINCT FROM NEW.tariff_id
 OR (NEW.snapshot->>'fee_vnd')::integer IS DISTINCT FROM NEW.freight_vnd
 OR (NEW.snapshot->>'dispatch_date')::date IS DISTINCT FROM NEW.dispatch_date
 OR (NEW.snapshot->>'arrives_from')::date IS DISTINCT FROM NEW.arrives_from
 OR (NEW.snapshot->>'arrives_to')::date IS DISTINCT FROM NEW.arrives_to
 OR NEW.arrives_from IS DISTINCT FROM NEW.dispatch_date+(NEW.snapshot->'tariff'->>'eta_min_days')::integer
 OR NEW.arrives_to IS DISTINCT FROM NEW.dispatch_date+(NEW.snapshot->'tariff'->>'eta_max_days')::integer
 OR NEW.payment_deadline IS DISTINCT FROM ((NEW.dispatch_date+1)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')
 THEN RAISE EXCEPTION 'External checkout proof mismatch or nonTEST target'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_array_elements((NEW.snapshot->'items')::jsonb) v
    WHERE jsonb_typeof(v->'variant_id') IS DISTINCT FROM 'number' OR jsonb_typeof(v->'quantity') IS DISTINCT FROM 'number' OR (v->>'quantity')::integer<=0)
 THEN RAISE EXCEPTION 'External packed quantities must be positive integers'; END IF;
 IF EXISTS(WITH packed AS (
    SELECT (v->>'variant_id')::integer variant,sum((v->>'quantity')::integer) units
    FROM jsonb_array_elements((NEW.snapshot->'items')::jsonb) v GROUP BY 1
   ), actual AS (
    SELECT i.variant_id variant,sum(i.quantity) units FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id
    WHERE s.id=NEW.parcel_id GROUP BY 1
   ) SELECT 1 FROM packed FULL JOIN actual USING(variant) WHERE packed.units IS DISTINCT FROM actual.units)
 THEN RAISE EXCEPTION 'External packed quantities do not match OrderItems'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS external_shipment_immutable ON public.external_shipments;
CREATE TRIGGER external_shipment_immutable BEFORE INSERT OR UPDATE OR DELETE ON public.external_shipments
FOR EACH ROW EXECUTE FUNCTION public.protect_external_shipment();
CREATE OR REPLACE FUNCTION public.reject_external_driver_job() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.deliveries d JOIN public.seller_orders s ON s.id=d.seller_order_id
    WHERE d.id=NEW.delivery_id AND (s.fulfillment_method='EXTERNAL' OR EXISTS(SELECT 1 FROM public.external_shipments e WHERE e.parcel_id=s.id)))
 THEN RAISE EXCEPTION 'External parcel cannot have an internal Driver job'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS external_driver_job_fence ON public.delivery_jobs;
CREATE TRIGGER external_driver_job_fence BEFORE INSERT OR UPDATE OF delivery_id ON public.delivery_jobs
FOR EACH ROW EXECUTE FUNCTION public.reject_external_driver_job();
REVOKE ALL ON public.external_shipments FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.external_shipments TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_shipment(),public.reject_external_driver_job() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_shipment(),public.reject_external_driver_job() TO flower_commercial_api;
COMMIT;
