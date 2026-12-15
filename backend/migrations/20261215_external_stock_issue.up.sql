-- Apply only on Commercial TEST with the existing verified-costing schema.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
ALTER TABLE public.inventory_issues ALTER COLUMN pickup_event_id DROP NOT NULL;
ALTER TABLE public.inventory_issues ADD COLUMN IF NOT EXISTS external_handoff_event_id integer;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.inventory_issues'::regclass AND conname='fk_inventory_external_handoff') THEN
  ALTER TABLE public.inventory_issues ADD CONSTRAINT fk_inventory_external_handoff FOREIGN KEY(external_handoff_event_id) REFERENCES public.external_shipment_events(id);
 END IF;
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.inventory_issues'::regclass AND conname='ck_inventory_issue_one_handoff') THEN
  ALTER TABLE public.inventory_issues ADD CONSTRAINT ck_inventory_issue_one_handoff CHECK((pickup_event_id IS NOT NULL)<>(external_handoff_event_id IS NOT NULL));
 END IF;
END $$;
CREATE OR REPLACE FUNCTION public.protect_external_inventory_issue() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE reserved integer; expected_cost numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Inventory issue history is append-only'; END IF;
 IF NEW.external_handoff_event_id IS NULL THEN
  IF EXISTS(SELECT 1 FROM public.external_shipments WHERE parcel_id=NEW.parcel_id)
  THEN RAISE EXCEPTION 'External inventory cannot use a Driver handoff'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.pickup_event_id IS NOT NULL OR NOT EXISTS(
   SELECT 1 FROM public.external_shipment_events e JOIN public.inventory_pickup_confirmations c ON c.parcel_id=e.parcel_id
   JOIN public.external_shipments x ON x.parcel_id=e.parcel_id JOIN public.seller_orders s ON s.id=e.parcel_id
   JOIN public.order_items i ON i.order_id=s.order_id AND i.shop_id=s.shop_id AND i.seller_id=s.seller_id
   JOIN public.inventory_batches b ON b.id=NEW.batch_id AND b.variant_id=i.variant_id
   WHERE e.id=NEW.external_handoff_event_id AND e.parcel_id=NEW.parcel_id AND e.action='HANDOFF'
     AND c.actor_id=e.actor_id AND c.evidence_ref='external-handoff:'||e.id::text
     AND i.id=NEW.order_item_id AND s.fulfillment_method='EXTERNAL'
     AND i.inventory_reservation->>'source'='BATCH'
     AND coalesce((i.inventory_reservation->>'released')::boolean,false)=false)
 THEN RAISE EXCEPTION 'Genuine external handoff and original reservation required'; END IF;
 SELECT sum((lot->>'quantity')::integer) INTO reserved
 FROM public.order_items i, json_array_elements(i.inventory_reservation->'lots') lot
 WHERE i.id=NEW.order_item_id AND (lot->>'batch_id')::integer=NEW.batch_id;
 SELECT unit_cost INTO expected_cost FROM public.inventory_lot_details WHERE batch_id=NEW.batch_id;
 IF reserved IS NULL OR NEW.quantity<>reserved OR NEW.unit_cost IS DISTINCT FROM expected_cost
    OR NEW.unit_cost IS NOT NULL AND (NEW.unit_cost<0 OR NEW.unit_cost::text IN ('NaN','Infinity','-Infinity'))
 THEN RAISE EXCEPTION 'External issue quantity/cost differs from reserved lot' USING ERRCODE='PCST1'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.inventory_pickup_confirmations c,jsonb_array_elements(c.allocation) lot
     WHERE c.parcel_id=NEW.parcel_id AND (lot->>'item_id')::integer=NEW.order_item_id
       AND (lot->>'batch_id')::integer=NEW.batch_id AND (lot->>'quantity')::integer=NEW.quantity)
 THEN RAISE EXCEPTION 'External pickup allocation differs'; END IF;
 NEW.created_at:=clock_timestamp() AT TIME ZONE 'UTC';
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_inventory_issue ON public.inventory_issues;
CREATE TRIGGER protect_external_inventory_issue BEFORE INSERT OR UPDATE OR DELETE ON public.inventory_issues
FOR EACH ROW EXECUTE FUNCTION public.protect_external_inventory_issue();
CREATE OR REPLACE FUNCTION public.protect_inventory_cost_source() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='INSERT' AND TG_TABLE_NAME='inventory_lot_details' THEN
  IF NEW.unit_cost<0 OR NEW.unit_cost::text IN ('NaN','Infinity','-Infinity') THEN RAISE EXCEPTION 'Finite nonnegative inventory cost required'; END IF;
  RETURN NEW;
 END IF;
 RAISE EXCEPTION 'Inventory cost/allocation history is append-only';
END $$;
DROP TRIGGER IF EXISTS protect_inventory_cost_source ON public.inventory_lot_details;
CREATE TRIGGER protect_inventory_cost_source BEFORE INSERT OR UPDATE OR DELETE ON public.inventory_lot_details
FOR EACH ROW EXECUTE FUNCTION public.protect_inventory_cost_source();
DROP TRIGGER IF EXISTS protect_inventory_cost_source ON public.inventory_pickup_confirmations;
CREATE TRIGGER protect_inventory_cost_source BEFORE UPDATE OR DELETE ON public.inventory_pickup_confirmations
FOR EACH ROW EXECUTE FUNCTION public.protect_inventory_cost_source();
DROP TRIGGER IF EXISTS protect_inventory_cost_truncate ON public.inventory_issues;
CREATE TRIGGER protect_inventory_cost_truncate BEFORE TRUNCATE ON public.inventory_issues
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_inventory_cost_source();
DROP TRIGGER IF EXISTS protect_inventory_cost_truncate ON public.inventory_lot_details;
CREATE TRIGGER protect_inventory_cost_truncate BEFORE TRUNCATE ON public.inventory_lot_details
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_inventory_cost_source();
DROP TRIGGER IF EXISTS protect_inventory_cost_truncate ON public.inventory_pickup_confirmations;
CREATE TRIGGER protect_inventory_cost_truncate BEFORE TRUNCATE ON public.inventory_pickup_confirmations
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_inventory_cost_source();
REVOKE ALL ON public.inventory_issues,public.inventory_lot_details,public.inventory_pickup_confirmations FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.inventory_lot_details,public.inventory_pickup_confirmations TO flower_commercial_api;
GRANT SELECT,INSERT ON public.inventory_issues TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_inventory_issue(),public.protect_inventory_cost_source() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_inventory_issue(),public.protect_inventory_cost_source() TO flower_commercial_api;
COMMIT;
