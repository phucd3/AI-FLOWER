-- TEST-only, append-only observation of settlement existence at physical return.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1517);
CREATE TABLE IF NOT EXISTS public.external_return_cost_basis (
 movement_id integer PRIMARY KEY REFERENCES public.inventory_movements(id),
 parcel_id integer NOT NULL REFERENCES public.seller_orders(id),
 observed_settlement_id integer REFERENCES public.seller_settlements(seller_order_id),
 recorded_at timestamp NOT NULL DEFAULT timezone('UTC',clock_timestamp()),
 CONSTRAINT ck_external_return_cost_parcel CHECK(observed_settlement_id IS NULL OR observed_settlement_id=parcel_id)
);
CREATE OR REPLACE FUNCTION public.guard_external_return_cost_basis() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE pid integer; observed integer;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Return cost basis history is append-only'; END IF;
 IF pg_trigger_depth()<2 THEN RAISE EXCEPTION 'Return cost basis must be captured atomically from a new movement'; END IF;
 SELECT x.parcel_id INTO pid FROM public.inventory_movements m
 JOIN public.inventory_issues x ON x.order_item_id=m.order_item_id AND x.batch_id=m.batch_id
 JOIN public.seller_orders p ON p.id=x.parcel_id
 WHERE m.id=NEW.movement_id AND p.fulfillment_method='EXTERNAL'
   AND m.action IN ('RETURN','RETURN_WASTE') AND m.external_inspection_event_id IS NOT NULL;
 SELECT seller_order_id INTO observed FROM public.seller_settlements WHERE seller_order_id=pid;
 IF pid IS NULL OR pid<>NEW.parcel_id OR observed IS DISTINCT FROM NEW.observed_settlement_id
 THEN RAISE EXCEPTION 'Return cost basis parcel/settlement observation mismatch'; END IF;
 NEW.recorded_at:=timezone('UTC',clock_timestamp());
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION public.capture_external_return_cost_basis() RETURNS trigger
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE pid integer; oid integer; observed integer;
BEGIN
 IF NEW.action NOT IN ('RETURN','RETURN_WASTE') THEN RETURN NEW; END IF;
 SELECT p.id,p.order_id INTO pid,oid FROM public.order_items i
 JOIN public.seller_orders p ON p.order_id=i.order_id AND p.shop_id=i.shop_id AND p.seller_id=i.seller_id
 WHERE i.id=NEW.order_item_id AND p.fulfillment_method='EXTERNAL';
 IF pid IS NULL THEN RETURN NEW; END IF;
 IF current_setting('transaction_isolation')<>'read committed'
 THEN RAISE EXCEPTION 'Fresh READ COMMITTED return proof required' USING ERRCODE='PCR01'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 IF NOT EXISTS(SELECT FROM public.commercial_order_origin WHERE order_id=oid AND data_mode='TEST' AND source='TEST' AND money_version=1)
    OR NOT EXISTS(SELECT FROM public.inventory_issues WHERE parcel_id=pid AND order_item_id=NEW.order_item_id AND batch_id=NEW.batch_id)
    OR NOT EXISTS(SELECT FROM public.external_claim_events WHERE id=NEW.external_inspection_event_id AND parcel_id=pid AND action='VERIFY_RETURN')
 THEN RAISE EXCEPTION 'Genuine TEST external return movement required' USING ERRCODE='PCR01'; END IF;
 -- VOLATILE statements read the current committed state after waiting for the parent lock.
 SELECT seller_order_id INTO observed FROM public.seller_settlements WHERE seller_order_id=pid;
 INSERT INTO public.external_return_cost_basis(movement_id,parcel_id,observed_settlement_id) VALUES(NEW.id,pid,observed);
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION public.reject_external_return_cost_truncate() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN RAISE EXCEPTION 'Return cost basis history cannot be truncated'; END $$;
DROP TRIGGER IF EXISTS guard_external_return_cost_basis ON public.external_return_cost_basis;
CREATE TRIGGER guard_external_return_cost_basis BEFORE INSERT OR UPDATE OR DELETE ON public.external_return_cost_basis
 FOR EACH ROW EXECUTE FUNCTION public.guard_external_return_cost_basis();
DROP TRIGGER IF EXISTS external_return_cost_truncate ON public.external_return_cost_basis;
CREATE TRIGGER external_return_cost_truncate BEFORE TRUNCATE ON public.external_return_cost_basis
 FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_return_cost_truncate();
DROP TRIGGER IF EXISTS capture_external_return_cost_basis ON public.inventory_movements;
CREATE TRIGGER capture_external_return_cost_basis AFTER INSERT ON public.inventory_movements
 FOR EACH ROW EXECUTE FUNCTION public.capture_external_return_cost_basis();
REVOKE ALL ON public.external_return_cost_basis FROM PUBLIC,flower_commercial_api;
GRANT SELECT ON public.external_return_cost_basis TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.guard_external_return_cost_basis(),public.capture_external_return_cost_basis(),public.reject_external_return_cost_truncate() FROM PUBLIC,flower_commercial_api;
-- Existing migrator owns the function/table; no new role or privilege is created.
COMMIT;
