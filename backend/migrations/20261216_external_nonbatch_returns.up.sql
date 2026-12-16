-- Supporting physical-return proof; never a financial ledger or fabricated cost/lot.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
CREATE TABLE IF NOT EXISTS public.external_nonbatch_returns (
 inspection_event_id integer NOT NULL REFERENCES public.external_claim_events(id),
 order_item_id integer NOT NULL REFERENCES public.order_items(id),
 variant_id integer NOT NULL REFERENCES public.product_variants(id),
 quantity integer NOT NULL CHECK(quantity>0),
 condition varchar(16) NOT NULL CHECK(condition IN ('GOOD','DAMAGED','EXPIRED','UNSALEABLE')),
 source varchar(16) NOT NULL CHECK(source IN ('VARIANT','PRE_ORDER')),
 stock_delta integer NOT NULL CHECK(stock_delta>=0 AND stock_delta<=quantity),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(inspection_event_id,order_item_id),
 CHECK(stock_delta=CASE WHEN condition='GOOD' AND source='VARIANT' THEN quantity ELSE 0 END)
);
CREATE OR REPLACE FUNCTION public.protect_external_nonbatch_return() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 -- Only the verified-inspection trigger can insert; even owner cannot rewrite/truncate.
 IF TG_OP<>'INSERT' OR pg_trigger_depth()<>2 THEN RAISE EXCEPTION 'Nonbatch return proof is captured only from verified inspection'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_nonbatch_return ON public.external_nonbatch_returns;
CREATE TRIGGER protect_external_nonbatch_return BEFORE INSERT OR UPDATE OR DELETE ON public.external_nonbatch_returns FOR EACH ROW EXECUTE FUNCTION public.protect_external_nonbatch_return();
CREATE OR REPLACE FUNCTION public.reject_external_nonbatch_truncate() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN RAISE EXCEPTION 'Nonbatch physical history cannot be truncated'; END $$;
DROP TRIGGER IF EXISTS nonbatch_return_truncate ON public.external_nonbatch_returns;
CREATE TRIGGER nonbatch_return_truncate BEFORE TRUNCATE ON public.external_nonbatch_returns FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_nonbatch_truncate();
CREATE OR REPLACE FUNCTION public.capture_external_nonbatch_return() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE line json; item public.order_items; variant public.product_variants; src text; delta integer;
BEGIN
 IF NEW.action<>'VERIFY_RETURN' THEN RETURN NEW; END IF;
 IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='public.external_claim_events'::regclass AND tgname='protect_external_claim' AND tgtype=31 AND tgqual IS NULL AND tgnargs=0 AND NOT tgisinternal AND NOT tgdeferrable AND NOT tginitdeferred AND tgfoid=to_regprocedure('public.protect_external_claim()') AND tgenabled IN ('O','A'))
 THEN RAISE EXCEPTION 'Claim authorization guard unavailable; no nonbatch stock change'; END IF;

 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Nonbatch returns require READ COMMITTED'; END IF;
 FOR line IN SELECT value FROM json_array_elements(NEW.details->'return_lines') WHERE value->>'batch_id' IS NULL LOOP
  SELECT i.* INTO STRICT item FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id
    WHERE s.id=NEW.parcel_id AND i.id=(line->>'order_item_id')::integer;
  src:=item.inventory_reservation->>'source';
  IF src NOT IN ('VARIANT','PRE_ORDER') OR src IS NULL THEN RAISE EXCEPTION 'Original nonbatch reservation required'; END IF;
  SELECT * INTO STRICT variant FROM public.product_variants WHERE id=item.variant_id FOR UPDATE;
  delta:=CASE WHEN src='VARIANT' AND line->>'condition'='GOOD' THEN (line->>'quantity')::integer ELSE 0 END;
  IF delta>0 AND (variant.availability_type<>'IN_STOCK' OR EXISTS(SELECT FROM public.inventory_batches WHERE variant_id=variant.id))
  THEN RAISE EXCEPTION 'Variant stock mode changed; reconcile returned goods before relisting'; END IF;
  INSERT INTO public.external_nonbatch_returns(inspection_event_id,order_item_id,variant_id,quantity,condition,source,stock_delta)
   VALUES(NEW.id,item.id,variant.id,(line->>'quantity')::integer,line->>'condition',src,delta);
  IF delta>0 THEN UPDATE public.product_variants SET stock_quantity=stock_quantity+delta WHERE id=variant.id; END IF;
 END LOOP;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS capture_external_nonbatch_return ON public.external_claim_events;
CREATE TRIGGER capture_external_nonbatch_return AFTER INSERT ON public.external_claim_events FOR EACH ROW EXECUTE FUNCTION public.capture_external_nonbatch_return();
REVOKE ALL ON public.external_nonbatch_returns FROM PUBLIC,flower_commercial_api;
GRANT SELECT ON public.external_nonbatch_returns TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.capture_external_nonbatch_return(),public.protect_external_nonbatch_return(),public.reject_external_nonbatch_truncate() FROM PUBLIC,flower_commercial_api;
COMMIT;
