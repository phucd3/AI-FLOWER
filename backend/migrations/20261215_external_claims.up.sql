-- Commercial TEST only. Claims/inspection are evidence and holds, not money movements.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
-- Existing lifecycle schemas need the additive action contract, not only CREATE IF NOT EXISTS.
ALTER TABLE public.external_shipment_events DROP CONSTRAINT IF EXISTS external_shipment_events_action_check;
ALTER TABLE public.external_shipment_events ADD CONSTRAINT external_shipment_events_action_check CHECK(action IN ('CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED','RECEIVE','RECEIVE_DISPUTED','DISPUTE'));
ALTER TABLE public.external_shipment_events DROP CONSTRAINT IF EXISTS ck_external_event_receipt;
ALTER TABLE public.external_shipment_events ADD CONSTRAINT ck_external_event_receipt CHECK((action IN ('RECEIVE','RECEIVE_DISPUTED'))=(receipt_json IS NOT NULL));

CREATE TABLE IF NOT EXISTS public.external_documents (
 id varchar(32) PRIMARY KEY CHECK(id ~ '^[0-9a-f]{32}$'),
 parcel_id integer NOT NULL REFERENCES public.external_shipments(parcel_id),
 actor_id integer NOT NULL REFERENCES public.users(id),
 sha256 varchar(64) NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 media_type varchar(20) NOT NULL CHECK(media_type='image/png'),
 byte_size integer NOT NULL CHECK(byte_size BETWEEN 1 AND 1048576),
 encrypted_content bytea NOT NULL CHECK(octet_length(encrypted_content) BETWEEN 100 AND 1500000),
 idempotency_key varchar(80) NOT NULL CHECK(idempotency_key ~ '^[A-Za-z0-9_.:-]{12,80}$'),
 request_fingerprint varchar(64) NOT NULL CHECK(request_fingerprint ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT uq_external_document_actor_key UNIQUE(actor_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_external_documents_parcel_id ON public.external_documents(parcel_id);
CREATE TABLE IF NOT EXISTS public.external_claim_events (
 id serial PRIMARY KEY,
 parcel_id integer NOT NULL REFERENCES public.external_shipments(parcel_id),
 root_id integer REFERENCES public.external_claim_events(id),
 dispute_event_id integer NOT NULL REFERENCES public.external_shipment_events(id),
 actor_id integer NOT NULL REFERENCES public.users(id),
 revision integer NOT NULL CHECK(revision>0),
 action varchar(24) NOT NULL CHECK(action IN ('OPEN','EVIDENCE','AUTHORIZE_RETURN','REPORT_RETURN','VERIFY_RETURN','RESOLVE')),
 reason varchar(1000) NOT NULL CHECK(length(btrim(reason)) BETWEEN 5 AND 1000),
 details json NOT NULL,
 idempotency_key varchar(80) NOT NULL CHECK(idempotency_key ~ '^[A-Za-z0-9_.:-]{12,80}$'),
 request_fingerprint varchar(64) NOT NULL CHECK(request_fingerprint ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT uq_external_claim_revision UNIQUE(parcel_id,revision),
 CONSTRAINT uq_external_claim_actor_key UNIQUE(actor_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_external_claim_events_parcel_id ON public.external_claim_events(parcel_id);
CREATE INDEX IF NOT EXISTS ix_external_claim_events_root_id ON public.external_claim_events(root_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_external_verified_return_report ON public.external_claim_events((details->>'report_event_id')) WHERE action='VERIFY_RETURN';
CREATE OR REPLACE FUNCTION public.protect_external_claim_document() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE oid integer; buyer integer; seller_user integer;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'External document history is append-only'; END IF;
 SELECT s.order_id,o.customer_id,v.user_id INTO oid,buyer,seller_user
 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id JOIN public.orders o ON o.id=s.order_id
 JOIN public.sellers v ON v.id=s.seller_id JOIN public.commercial_order_origin origin ON origin.order_id=o.id
 WHERE s.id=NEW.parcel_id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
   AND s.fulfillment_method='EXTERNAL' AND o.delivery_type='EXTERNAL';
 IF oid IS NULL THEN RAISE EXCEPTION 'External TEST parcel required'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 IF NOT EXISTS(SELECT FROM public.users WHERE id=NEW.actor_id AND status='ACTIVE'
   AND (role='CUSTOMER' AND id=buyer OR role='SELLER' AND id=seller_user OR role='ADMIN'))
 THEN RAISE EXCEPTION 'External evidence actor mismatch'; END IF;
 IF NEW.id !~ '^[0-9a-f]{32}$' OR NEW.sha256 !~ '^[0-9a-f]{64}$' OR NEW.media_type<>'image/png'
   OR NEW.byte_size NOT BETWEEN 1 AND 1048576 OR octet_length(NEW.encrypted_content) NOT BETWEEN 100 AND 1500000
   OR NEW.idempotency_key !~ '^[A-Za-z0-9_.:-]{12,80}$' OR NEW.request_fingerprint !~ '^[0-9a-f]{64}$'
 THEN RAISE EXCEPTION 'Invalid external document metadata'; END IF;
 IF (SELECT count(*) FROM public.external_documents WHERE parcel_id=NEW.parcel_id)>=20 THEN RAISE EXCEPTION 'External document quota reached'; END IF;
 NEW.created_at:=clock_timestamp();RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_claim_document ON public.external_documents;
CREATE TRIGGER protect_external_claim_document BEFORE INSERT OR UPDATE OR DELETE ON public.external_documents
FOR EACH ROW EXECUTE FUNCTION public.protect_external_claim_document();
-- Authoritative closure projection; history is never rewritten to RELEASE.
CREATE OR REPLACE FUNCTION public.external_claim_root_closed(rid integer) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public AS $$
DECLARE resolution public.external_claim_events; authorized_return public.external_claim_events; line json; item json; verification record; n numeric;
BEGIN
 SELECT * INTO resolution FROM public.external_claim_events WHERE root_id=rid AND action='RESOLVE';
 IF resolution.id IS NULL THEN RETURN false; END IF;
 IF resolution.details->>'outcome'='RELEASE' THEN RETURN true; END IF;
 IF resolution.details->>'outcome'<>'REFUND_AUTHORIZED' THEN RETURN false; END IF;
 IF NOT EXISTS(SELECT FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED'
     AND c.details->>'external_resolution_id'=resolution.id::text) THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED'
     AND c.details->>'external_resolution_id'=resolution.id::text AND (c.details->>'channel' IS DISTINCT FROM 'PAYOS'
       OR c.details->>'funded_by' IS DISTINCT FROM 'PLATFORM' OR ((c.details->>'goods')::numeric+(c.details->>'freight')::numeric>0 AND c.movement_ref IS NULL) OR c.outcome->>'refund_destination' IS DISTINCT FROM 'ORIGINAL')) THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='PENDING'
     AND c.details->>'external_resolution_id'=resolution.id::text) THEN RETURN false; END IF;
 IF (SELECT coalesce(sum((c.details->>'goods')::numeric),0) FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED' AND c.details->>'external_resolution_id'=resolution.id::text) IS DISTINCT FROM (resolution.details->>'goods_vnd')::numeric
 OR (SELECT coalesce(sum((c.details->>'freight')::numeric),0) FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED' AND c.details->>'external_resolution_id'=resolution.id::text) IS DISTINCT FROM (resolution.details->>'freight_vnd')::numeric THEN RETURN false; END IF;
 FOR line IN SELECT value FROM json_array_elements(coalesce(resolution.details->'refund_units','[]')) LOOP
  SELECT coalesce(sum((u->>'quantity')::numeric),0) INTO n FROM public.financial_cases c CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.details::jsonb->'unit_allocation','[]')) u
   WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED' AND c.details->>'external_resolution_id'=resolution.id::text AND u->>'item_id'=line->>'order_item_id';
  IF n IS DISTINCT FROM (line->>'quantity')::numeric THEN RETURN false; END IF;
 END LOOP;
 SELECT * INTO authorized_return FROM public.external_claim_events WHERE root_id=rid AND action='AUTHORIZE_RETURN';
 IF authorized_return.id IS NULL THEN RETURN true; END IF;
 IF to_regclass('public.inventory_movements') IS NULL THEN RETURN false; END IF;
 FOR line IN SELECT value FROM json_array_elements(authorized_return.details->'lines') LOOP
  SELECT coalesce(sum((value->>'quantity')::numeric),0) INTO n FROM public.external_claim_events e CROSS JOIN LATERAL json_array_elements(e.details->'return_lines')
   WHERE e.root_id=rid AND e.action='VERIFY_RETURN' AND value->>'order_item_id'=line->>'order_item_id';
  IF n IS DISTINCT FROM (line->>'quantity')::numeric THEN RETURN false; END IF;
 END LOOP;
 FOR verification IN SELECT * FROM public.external_claim_events WHERE root_id=rid AND action='VERIFY_RETURN' LOOP
  FOR item IN SELECT value FROM json_array_elements(verification.details->'return_lines') LOOP
   IF item->>'batch_id' IS NULL THEN
    IF to_regclass('public.external_nonbatch_returns') IS NULL THEN RETURN false; END IF;
    EXECUTE 'SELECT quantity FROM public.external_nonbatch_returns WHERE inspection_event_id=$1 AND order_item_id=$2' INTO n USING verification.id,(item->>'order_item_id')::integer;
   ELSE
   SELECT coalesce(sum(quantity),0) INTO n FROM public.inventory_movements WHERE external_inspection_event_id=verification.id
     AND order_item_id=(item->>'order_item_id')::integer AND batch_id=(item->>'batch_id')::integer AND action IN ('RETURN','RETURN_WASTE');
   END IF;
   IF n IS DISTINCT FROM (item->>'quantity')::numeric THEN RETURN false; END IF;
  END LOOP;
 END LOOP;
 RETURN true;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION public.external_claim_root_closed(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.external_claim_root_closed(integer) TO flower_commercial_api;
CREATE OR REPLACE FUNCTION public.protect_external_claim() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE oid integer; buyer integer; seller_user integer; role_name text; previous_revision integer; root public.external_claim_events; line json; doc json; allowed text[]; report public.external_claim_events;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'External claim history is append-only'; END IF;
 SELECT s.order_id,o.customer_id,v.user_id INTO oid,buyer,seller_user
 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id JOIN public.orders o ON o.id=s.order_id
 JOIN public.sellers v ON v.id=s.seller_id JOIN public.commercial_order_origin origin ON origin.order_id=o.id
 WHERE s.id=NEW.parcel_id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
   AND s.fulfillment_method='EXTERNAL' AND o.delivery_type='EXTERNAL';
 IF oid IS NULL THEN RAISE EXCEPTION 'External TEST parcel required'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 SELECT role INTO role_name FROM public.users WHERE id=NEW.actor_id AND status='ACTIVE';
 IF role_name IS NULL OR role_name='CUSTOMER' AND NEW.actor_id<>buyer OR role_name='SELLER' AND NEW.actor_id<>seller_user
    OR role_name NOT IN ('CUSTOMER','SELLER','ADMIN') THEN RAISE EXCEPTION 'External claim actor mismatch'; END IF;
 IF NEW.action='OPEN' AND role_name<>'CUSTOMER' OR NEW.action='REPORT_RETURN' AND role_name<>'SELLER'
    OR NEW.action IN ('AUTHORIZE_RETURN','VERIFY_RETURN','RESOLVE') AND (role_name<>'ADMIN' OR (SELECT count(*) FROM public.users WHERE role='ADMIN')<>1)
 THEN RAISE EXCEPTION 'External claim role mismatch'; END IF;
 IF NOT EXISTS(SELECT FROM public.external_shipment_events WHERE id=NEW.dispute_event_id AND parcel_id=NEW.parcel_id AND actor_id=buyer AND action='DISPUTE')
 THEN RAISE EXCEPTION 'Original Customer dispute required'; END IF;
 SELECT coalesce(max(revision),0) INTO previous_revision FROM public.external_claim_events WHERE parcel_id=NEW.parcel_id;
 IF NEW.revision<>previous_revision+1 THEN RAISE EXCEPTION 'External claim revision conflict'; END IF;
 IF NEW.action NOT IN ('OPEN','EVIDENCE','AUTHORIZE_RETURN','REPORT_RETURN','VERIFY_RETURN','RESOLVE') OR json_typeof(NEW.details) IS DISTINCT FROM 'object'
    OR length(btrim(NEW.reason)) NOT BETWEEN 5 AND 1000 OR NEW.idempotency_key !~ '^[A-Za-z0-9_.:-]{12,80}$' OR NEW.request_fingerprint !~ '^[0-9a-f]{64}$'
 THEN RAISE EXCEPTION 'Invalid external claim payload'; END IF;
 IF NEW.action='OPEN' THEN
  IF NEW.root_id IS NOT NULL OR NEW.details->>'claim_type' IS NULL OR NEW.details->>'claim_type' NOT IN ('NOT_RECEIVED','DAMAGED','WRONG_ITEM','MISSING_ITEMS')
    OR EXISTS(SELECT FROM public.external_claim_events r WHERE r.parcel_id=NEW.parcel_id AND r.action='OPEN'
        AND NOT public.external_claim_root_closed(r.id))
  THEN RAISE EXCEPTION 'An existing claim remains open or claim classification invalid'; END IF;
 ELSE
  SELECT * INTO root FROM public.external_claim_events WHERE id=NEW.root_id AND parcel_id=NEW.parcel_id AND action='OPEN';
  IF root.id IS NULL OR root.dispute_event_id<>NEW.dispute_event_id OR public.external_claim_root_closed(root.id) OR EXISTS(
      SELECT FROM public.external_claim_events d WHERE d.root_id=root.id AND d.action='RESOLVE' AND (d.details->>'outcome'='RELEASE' OR NEW.action='RESOLVE'))
  THEN RAISE EXCEPTION 'External root claim missing or closed'; END IF;
 END IF;
 allowed:=CASE NEW.action WHEN 'OPEN' THEN ARRAY['claim_type','lines','document_ids'] WHEN 'EVIDENCE' THEN ARRAY['document_ids']
   WHEN 'AUTHORIZE_RETURN' THEN ARRAY['lines','document_ids'] WHEN 'REPORT_RETURN' THEN ARRAY['return_lines','document_ids']
   WHEN 'VERIFY_RETURN' THEN ARRAY['report_event_id','return_lines','document_ids']
   WHEN 'RESOLVE' THEN ARRAY['outcome','responsibility','goods_vnd','freight_vnd','document_ids','refund_units'] END;
 IF EXISTS(SELECT FROM json_object_keys(NEW.details) k WHERE NOT k=ANY(allowed)) THEN RAISE EXCEPTION 'Unexpected claim field'; END IF;
 IF json_typeof(NEW.details->'document_ids') IS DISTINCT FROM 'array' OR json_array_length(NEW.details->'document_ids')>5
    OR NEW.action<>'OPEN' AND json_array_length(NEW.details->'document_ids')=0
    OR (SELECT count(*) FROM json_array_elements(NEW.details->'document_ids'))<>(SELECT count(DISTINCT value::text) FROM json_array_elements(NEW.details->'document_ids'))
 THEN RAISE EXCEPTION 'Claim document references required'; END IF;
 FOR doc IN SELECT value FROM json_array_elements(NEW.details->'document_ids') LOOP
  IF json_typeof(doc) IS DISTINCT FROM 'string' OR NOT EXISTS(SELECT FROM public.external_documents d WHERE d.id=doc#>>'{}' AND d.parcel_id=NEW.parcel_id
      AND (role_name='ADMIN' OR d.actor_id=NEW.actor_id)) THEN RAISE EXCEPTION 'External document owner/parcel mismatch'; END IF;
 END LOOP;
 IF NEW.action IN ('OPEN','AUTHORIZE_RETURN') THEN
  IF json_typeof(NEW.details->'lines') IS DISTINCT FROM 'array' OR json_array_length(NEW.details->'lines') NOT BETWEEN 1 AND 100
     OR (SELECT count(*) FROM json_array_elements(NEW.details->'lines'))<>(SELECT count(DISTINCT value->>'order_item_id') FROM json_array_elements(NEW.details->'lines'))
  THEN RAISE EXCEPTION 'Exact unique claim lines required'; END IF;
  FOR line IN SELECT value FROM json_array_elements(NEW.details->'lines') LOOP
   IF json_typeof(line->'order_item_id') IS DISTINCT FROM 'number' OR json_typeof(line->'quantity') IS DISTINCT FROM 'number'
      OR (line->>'order_item_id') !~ '^[1-9][0-9]*$' OR (line->>'quantity') !~ '^[1-9][0-9]*$' OR NOT EXISTS(
        SELECT FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id
        WHERE s.id=NEW.parcel_id AND i.id::numeric=(line->>'order_item_id')::numeric AND i.quantity>=(line->>'quantity')::numeric)
   THEN RAISE EXCEPTION 'Claim lines exceed purchased parcel'; END IF;
  END LOOP;
 END IF;
 IF NEW.action='AUTHORIZE_RETURN' AND EXISTS(SELECT FROM public.external_claim_events WHERE root_id=NEW.root_id AND action='AUTHORIZE_RETURN') THEN RAISE EXCEPTION 'Return already authorized'; END IF;
 IF NEW.action IN ('REPORT_RETURN','VERIFY_RETURN') THEN
  IF NOT EXISTS(SELECT FROM public.external_claim_events WHERE root_id=NEW.root_id AND action='AUTHORIZE_RETURN')
     OR to_regclass('public.inventory_issues') IS NULL OR json_typeof(NEW.details->'return_lines') IS DISTINCT FROM 'array'
     OR json_array_length(NEW.details->'return_lines') NOT BETWEEN 1 AND 100
     OR (SELECT count(*) FROM json_array_elements(NEW.details->'return_lines'))<>(SELECT count(DISTINCT (value->>'order_item_id',value->>'batch_id')) FROM json_array_elements(NEW.details->'return_lines'))
  THEN RAISE EXCEPTION 'Authorized physical return scope required'; END IF;
  FOR line IN SELECT value FROM json_array_elements(NEW.details->'return_lines') LOOP
   IF line->>'batch_id' IS NULL THEN
    IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='public.external_claim_events'::regclass AND tgname='capture_external_nonbatch_return' AND tgtype=5 AND tgqual IS NULL AND tgnargs=0 AND tgenabled IN ('O','A') AND tgfoid=to_regprocedure('public.capture_external_nonbatch_return()'))
      OR to_regclass('public.external_nonbatch_returns') IS NULL
      OR json_typeof(line->'order_item_id') IS DISTINCT FROM 'number' OR (line->>'order_item_id') !~ '^[1-9][0-9]*$'
      OR json_typeof(line->'quantity') IS DISTINCT FROM 'number' OR (line->>'quantity') !~ '^[1-9][0-9]*$'
      OR line->>'condition' IS NULL OR line->>'condition' NOT IN ('GOOD','DAMAGED','EXPIRED','UNSALEABLE')
      OR NOT EXISTS(SELECT FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id
        WHERE s.id=NEW.parcel_id AND i.id::numeric=(line->>'order_item_id')::numeric AND i.inventory_reservation->>'source' IN ('VARIANT','PRE_ORDER')
          AND i.inventory_reservation->>'stock_quantity'=CASE WHEN i.inventory_reservation->>'source'='VARIANT' THEN i.quantity::text ELSE '0' END
          AND i.quantity>=(line->>'quantity')::numeric+coalesce((SELECT sum((v->>'quantity')::numeric) FROM public.external_claim_events e,json_array_elements(e.details->'return_lines') v
           WHERE e.parcel_id=NEW.parcel_id AND e.action='VERIFY_RETURN' AND v->>'order_item_id'=line->>'order_item_id' AND v->>'batch_id' IS NULL),0)
          AND EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=s.id AND action='HANDOFF'))
    THEN RAISE EXCEPTION 'Nonbatch return exceeds actual handoff or proof unavailable'; END IF;
   ELSE
   IF json_typeof(line->'order_item_id') IS DISTINCT FROM 'number' OR json_typeof(line->'batch_id') IS DISTINCT FROM 'number' OR json_typeof(line->'quantity') IS DISTINCT FROM 'number'
      OR (line->>'order_item_id') !~ '^[1-9][0-9]*$' OR (line->>'batch_id') !~ '^[1-9][0-9]*$' OR (line->>'quantity') !~ '^[1-9][0-9]*$'
      OR line->>'condition' IS NULL OR line->>'condition' NOT IN ('GOOD','DAMAGED','EXPIRED','UNSALEABLE') OR NOT EXISTS(
        SELECT FROM public.inventory_issues WHERE parcel_id=NEW.parcel_id AND order_item_id::numeric=(line->>'order_item_id')::numeric
          AND batch_id::numeric=(line->>'batch_id')::numeric AND quantity>=(line->>'quantity')::numeric+coalesce((SELECT sum((v->>'quantity')::numeric)
          FROM public.external_claim_events e,json_array_elements(e.details->'return_lines') v
          WHERE e.parcel_id=NEW.parcel_id AND e.action='VERIFY_RETURN' AND v->>'order_item_id'=line->>'order_item_id' AND v->>'batch_id'=line->>'batch_id'),0)
          AND external_handoff_event_id IS NOT NULL)
   THEN RAISE EXCEPTION 'Return exceeds actual external issue'; END IF;
   END IF;
  END LOOP;
  IF EXISTS(SELECT FROM (SELECT (value->>'order_item_id')::numeric iid,sum((value->>'quantity')::numeric) qty FROM json_array_elements(NEW.details->'return_lines') GROUP BY 1) actual
    WHERE NOT EXISTS(SELECT FROM public.external_claim_events a,json_array_elements(a.details->'lines') l
      WHERE a.root_id=NEW.root_id AND a.action='AUTHORIZE_RETURN' AND (l->>'order_item_id')::numeric=actual.iid AND (l->>'quantity')::numeric>=actual.qty+coalesce((SELECT sum((v->>'quantity')::numeric)
        FROM public.external_claim_events e,json_array_elements(e.details->'return_lines') v
        WHERE e.root_id=NEW.root_id AND e.action='VERIFY_RETURN' AND (v->>'order_item_id')::numeric=actual.iid),0)))
  THEN RAISE EXCEPTION 'Return exceeds Admin authorization'; END IF;
 END IF;
 IF NEW.action='VERIFY_RETURN' THEN
  SELECT * INTO report FROM public.external_claim_events WHERE root_id=NEW.root_id AND action='REPORT_RETURN' ORDER BY revision DESC LIMIT 1;
  IF json_typeof(NEW.details->'report_event_id') IS DISTINCT FROM 'number' OR (NEW.details->>'report_event_id')::numeric IS DISTINCT FROM report.id
     OR (NEW.details->'return_lines')::jsonb IS DISTINCT FROM (report.details->'return_lines')::jsonb
     OR EXISTS(SELECT FROM public.external_claim_events WHERE root_id=NEW.root_id AND action='VERIFY_RETURN' AND details->>'report_event_id'=NEW.details->>'report_event_id')
     OR EXISTS(SELECT FROM json_array_elements(report.details->'document_ids') d WHERE NOT (NEW.details->'document_ids')::jsonb @> jsonb_build_array(d))
  THEN RAISE EXCEPTION 'Verification must match latest reported physical return'; END IF;
 END IF;
 IF NEW.action='RESOLVE' THEN
  IF NEW.details::jsonb ? 'refund_units' THEN
   IF jsonb_typeof(NEW.details::jsonb->'refund_units') IS DISTINCT FROM 'array' OR (SELECT count(*) FROM jsonb_array_elements(NEW.details::jsonb->'refund_units'))<>(SELECT count(DISTINCT value->>'order_item_id') FROM jsonb_array_elements(NEW.details::jsonb->'refund_units')) THEN RAISE EXCEPTION 'Unique approved refund quantities required'; END IF;
   FOR line IN SELECT value::json FROM jsonb_array_elements(NEW.details::jsonb->'refund_units') LOOP
    IF line->>'quantity' !~ '^[1-9][0-9]*$' OR line->>'order_item_id' !~ '^[1-9][0-9]*$' OR NOT EXISTS(SELECT FROM json_array_elements(root.details->'lines') q WHERE q->>'order_item_id'=line->>'order_item_id' AND (q->>'quantity')::numeric>=(line->>'quantity')::numeric) THEN RAISE EXCEPTION 'Approved refund units must stay within original claim'; END IF;
   END LOOP;
  END IF;
  IF NEW.details->>'outcome'='REFUND_AUTHORIZED' AND (NEW.details->>'responsibility'='SELLER' OR root.details->>'claim_type'='NOT_RECEIVED')
   AND NOT EXISTS(SELECT FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=NEW.parcel_id AND i.quantity>coalesce((SELECT (q->>'quantity')::numeric FROM json_array_elements(coalesce(NEW.details->'refund_units','[]')) q WHERE q->>'order_item_id'=i.id::text),0)+coalesce((SELECT sum((u->>'quantity')::numeric) FROM public.financial_cases c CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.details::jsonb->'unit_allocation','[]')) u WHERE c.parcel_id=NEW.parcel_id AND c.kind='REFUND' AND c.status='APPLIED' AND u->>'item_id'=i.id::text),0))
   AND (NEW.details->>'freight_vnd')::numeric IS DISTINCT FROM (SELECT x.freight_vnd-coalesce((SELECT sum((c.details->>'freight')::numeric) FROM public.financial_cases c WHERE c.parcel_id=NEW.parcel_id AND c.kind='REFUND' AND c.status='APPLIED'),0) FROM public.external_shipments x WHERE x.parcel_id=NEW.parcel_id)
  THEN RAISE EXCEPTION 'Full parcel Seller fault or loss requires all remaining collected freight'; END IF;
  IF NEW.details->>'responsibility' IS NULL OR NEW.details->>'responsibility' NOT IN ('SELLER','CARRIER','CUSTOMER') OR NEW.details->>'outcome' IS NULL
      OR NEW.details->>'outcome' NOT IN ('RELEASE','REFUND_AUTHORIZED') THEN RAISE EXCEPTION 'Evidence-based resolution required'; END IF;
  IF NEW.details->>'outcome'='RELEASE' AND NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=NEW.parcel_id AND action IN ('RECEIVE','RECEIVE_DISPUTED') AND actor_id=buyer)
  THEN RAISE EXCEPTION 'Customer receipt required before release'; END IF;
  IF NEW.details->>'outcome'='RELEASE' AND EXISTS(SELECT FROM public.external_claim_events WHERE root_id=NEW.root_id AND action IN ('AUTHORIZE_RETURN','VERIFY_RETURN'))
  THEN RAISE EXCEPTION 'Physical returns still require financial reconciliation'; END IF;
  IF NEW.details->>'outcome'='REFUND_AUTHORIZED' AND (json_typeof(NEW.details->'goods_vnd') IS DISTINCT FROM 'number'
      OR json_typeof(NEW.details->'freight_vnd') IS DISTINCT FROM 'number' OR (NEW.details->>'goods_vnd') !~ '^[0-9]+$' OR (NEW.details->>'freight_vnd') !~ '^[0-9]+$'
      OR NOT EXISTS(SELECT FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id WHERE s.id=NEW.parcel_id
        AND (NEW.details->>'goods_vnd')::numeric<=s.subtotal AND (NEW.details->>'freight_vnd')::numeric<=x.freight_vnd
        AND ((NEW.details->>'goods_vnd')::numeric+(NEW.details->>'freight_vnd')::numeric>0 OR jsonb_array_length(coalesce(NEW.details::jsonb->'refund_units','[]'))>0)))
  THEN RAISE EXCEPTION 'Refund authorization exceeds paid goods/freight'; END IF;
 END IF;
 NEW.created_at:=clock_timestamp();RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_claim ON public.external_claim_events;
CREATE TRIGGER protect_external_claim BEFORE INSERT OR UPDATE OR DELETE ON public.external_claim_events
FOR EACH ROW EXECUTE FUNCTION public.protect_external_claim();
CREATE OR REPLACE FUNCTION public.reject_external_claim_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'External claim/document history is append-only'; END $$;
DROP TRIGGER IF EXISTS external_claim_truncate ON public.external_claim_events;
CREATE TRIGGER external_claim_truncate BEFORE TRUNCATE ON public.external_claim_events FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_claim_truncate();
DROP TRIGGER IF EXISTS external_document_truncate ON public.external_documents;
CREATE TRIGGER external_document_truncate BEFORE TRUNCATE ON public.external_documents FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_claim_truncate();

ALTER TABLE public.operation_notifications ADD COLUMN IF NOT EXISTS external_claim_event_id integer;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.operation_notifications'::regclass AND conname='fk_operation_claim_event') THEN
  ALTER TABLE public.operation_notifications ADD CONSTRAINT fk_operation_claim_event FOREIGN KEY(external_claim_event_id) REFERENCES public.external_claim_events(id);
 END IF;
END $$;
ALTER TABLE public.operation_notifications DROP CONSTRAINT IF EXISTS ck_operation_one_source;
ALTER TABLE public.operation_notifications ADD CONSTRAINT ck_operation_one_source CHECK(num_nonnulls(audit_id,external_event_id,external_claim_event_id)=1);
CREATE UNIQUE INDEX IF NOT EXISTS uq_operation_notification_claim ON public.operation_notifications(external_claim_event_id,recipient_id);
CREATE OR REPLACE FUNCTION public.protect_operation_notification() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE label text; expected_recipient integer; pid integer; buyer integer; seller_user integer; actor_role text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Notification history cannot be deleted'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.read_at IS NOT NULL THEN RAISE EXCEPTION 'New notifications must be unread'; END IF;
  NEW.created_at:=clock_timestamp() AT TIME ZONE 'UTC';
  IF NEW.external_claim_event_id IS NOT NULL THEN
   SELECT e.parcel_id,o.customer_id,v.user_id,u.role,CASE e.action
      WHEN 'OPEN' THEN 'Khách mở hồ sơ' WHEN 'EVIDENCE' THEN 'Bổ sung chứng từ'
      WHEN 'AUTHORIZE_RETURN' THEN 'Admin yêu cầu hoàn hàng' WHEN 'REPORT_RETURN' THEN 'Shop báo đã kiểm hàng hoàn'
      WHEN 'VERIFY_RETURN' THEN 'Admin xác minh kiểm hàng hoàn' WHEN 'RESOLVE' THEN 'Admin kết luận hồ sơ' END
   INTO pid,buyer,seller_user,actor_role,label
   FROM public.external_claim_events e JOIN public.seller_orders s ON s.id=e.parcel_id JOIN public.orders o ON o.id=s.order_id
   JOIN public.sellers v ON v.id=s.seller_id JOIN public.users u ON u.id=e.actor_id WHERE e.id=NEW.external_claim_event_id;
   IF label IS NULL OR NOT (NEW.recipient_id=CASE WHEN actor_role='CUSTOMER' THEN seller_user WHEN actor_role='SELLER' THEN buyer ELSE buyer END
         OR actor_role='ADMIN' AND NEW.recipient_id=seller_user)
      OR NEW.audit_id IS NOT NULL OR NEW.external_event_id IS NOT NULL
      OR NEW.title IS DISTINCT FROM 'Hồ sơ kiện #'||pid::text
      OR NEW.body IS DISTINCT FROM label||'. Mở hồ sơ để xem chứng từ và kết luận.'
   THEN RAISE EXCEPTION 'Invalid claim notification participant/template'; END IF;
  ELSIF NEW.audit_id IS NOT NULL THEN
   IF NEW.external_event_id IS NOT NULL OR NOT EXISTS(SELECT 1 FROM public.admin_operation_audits WHERE id=NEW.audit_id AND action='NOTIFY')
     OR NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.recipient_id AND role IN ('CUSTOMER','SELLER','DRIVER'))
   THEN RAISE EXCEPTION 'Invalid notification audience or audit'; END IF;
  ELSE
   SELECT e.parcel_id,CASE WHEN e.action IN ('RECEIVE','RECEIVE_DISPUTED','DISPUTE') THEN v.user_id ELSE o.customer_id END,
     CASE e.state WHEN 'CONFIRMED' THEN 'Shop đã xác nhận' WHEN 'PREPARING' THEN 'Shop đang chuẩn bị'
      WHEN 'PACKED' THEN 'Đã đóng gói' WHEN 'IN_TRANSIT' THEN 'Shop báo đã bàn giao hãng'
      WHEN 'DELIVERY_REPORTED' THEN 'Shop báo đã giao · chờ bạn xác nhận' WHEN 'DELIVERY_FAILED' THEN 'Shop báo giao không thành công'
      WHEN 'RETURN_REPORTED' THEN 'Shop báo hàng đã hoàn về · chờ đối soát' WHEN 'RECEIVED' THEN 'Khách đã xác nhận nhận hàng'
      WHEN 'DISPUTED' THEN 'Có tranh chấp · chờ xử lý' END
   INTO pid,expected_recipient,label
   FROM public.external_shipment_events e JOIN public.seller_orders s ON s.id=e.parcel_id
   JOIN public.orders o ON o.id=s.order_id JOIN public.sellers v ON v.id=s.seller_id WHERE e.id=NEW.external_event_id;
   IF expected_recipient IS NULL OR NEW.recipient_id<>expected_recipient OR label IS NULL
      OR NEW.title IS DISTINCT FROM 'Cập nhật kiện #'||pid::text
      OR NEW.body IS DISTINCT FROM label||'. Mở chi tiết đơn để xem lịch sử và mã vận đơn.'
   THEN RAISE EXCEPTION 'Invalid external notification participant or template'; END IF;
  END IF;
 ELSE
  IF ROW(NEW.id,NEW.audit_id,NEW.external_event_id,NEW.external_claim_event_id,NEW.recipient_id,NEW.title,NEW.body,NEW.created_at)
    IS DISTINCT FROM ROW(OLD.id,OLD.audit_id,OLD.external_event_id,OLD.external_claim_event_id,OLD.recipient_id,OLD.title,OLD.body,OLD.created_at)
     OR OLD.read_at IS NOT NULL OR NEW.read_at IS NULL
  THEN RAISE EXCEPTION 'Only the first read timestamp may be recorded'; END IF;
 END IF;
 RETURN NEW;
END $$;

-- Optional existing inventory engine: add an external inspection source, not a fake Driver event.
DO $$ BEGIN
 IF to_regclass('public.inventory_movements') IS NOT NULL THEN
  ALTER TABLE public.inventory_movements ADD COLUMN IF NOT EXISTS external_inspection_event_id integer;
  IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.inventory_movements'::regclass AND conname='fk_inventory_external_inspection') THEN
   ALTER TABLE public.inventory_movements ADD CONSTRAINT fk_inventory_external_inspection FOREIGN KEY(external_inspection_event_id) REFERENCES public.external_claim_events(id);
  END IF;
  ALTER TABLE public.inventory_movements DROP CONSTRAINT IF EXISTS inventory_movements_disposition_check;
  ALTER TABLE public.inventory_movements ADD CONSTRAINT inventory_movements_disposition_check CHECK(disposition IN ('GOOD','DAMAGED','EXPIRED','UNSALEABLE'));
 END IF;
END $$;
CREATE OR REPLACE FUNCTION public.protect_external_return_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE pid integer; oid integer; owner_id integer; proof public.external_claim_events; line json; already bigint; issued integer;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Inventory movement history is append-only'; END IF;
 IF NEW.order_item_id IS NULL THEN
  IF NEW.external_inspection_event_id IS NOT NULL THEN RAISE EXCEPTION 'External return requires a purchased line'; END IF;
  RETURN NEW;
 END IF;
 SELECT s.id,s.order_id,v.user_id INTO pid,oid,owner_id FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id
 JOIN public.sellers v ON v.id=s.seller_id JOIN public.external_shipments x ON x.parcel_id=s.id WHERE i.id=NEW.order_item_id;
 IF pid IS NULL THEN
  IF NEW.external_inspection_event_id IS NOT NULL THEN RAISE EXCEPTION 'Internal stock cannot cite external inspection'; END IF;
  RETURN NEW;
 END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 SELECT * INTO proof FROM public.external_claim_events WHERE id=NEW.external_inspection_event_id AND parcel_id=pid AND action='VERIFY_RETURN';
 IF proof.id IS NULL OR NEW.actor_id<>owner_id OR NOT EXISTS(SELECT FROM public.users WHERE id=NEW.actor_id AND role='SELLER' AND status='ACTIVE')
    OR NEW.refund_case_id IS NOT NULL OR NEW.incident_event_id IS NOT NULL OR NEW.action NOT IN ('RETURN','RETURN_WASTE')
 THEN RAISE EXCEPTION 'Verified external inspection and active Seller required'; END IF;
 SELECT value INTO line FROM json_array_elements(proof.details->'return_lines')
 WHERE (value->>'order_item_id')::numeric=NEW.order_item_id AND (value->>'batch_id')::numeric=NEW.batch_id;
 IF line IS NULL OR NEW.quantity<=0 OR (NEW.disposition IS DISTINCT FROM line->>'condition' AND NOT (
       line->>'condition'='GOOD' AND NEW.disposition='EXPIRED' AND EXISTS(SELECT FROM public.inventory_batches WHERE id=NEW.batch_id AND expires_at<(clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date)))
    OR NEW.action IS DISTINCT FROM (CASE WHEN NEW.disposition='GOOD' THEN 'RETURN' ELSE 'RETURN_WASTE' END)
 THEN RAISE EXCEPTION 'External return differs from verified physical inspection'; END IF;
 IF NEW.action='RETURN' AND EXISTS(SELECT FROM public.inventory_batches WHERE id=NEW.batch_id
      AND (expires_at<(clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date OR status NOT IN ('ACTIVE','DEPLETED','SALE_CLOSED')))
 THEN RAISE EXCEPTION 'Expired or closed stock cannot return to sellable inventory'; END IF;
 SELECT coalesce(sum(quantity),0) INTO already FROM public.inventory_movements WHERE external_inspection_event_id=proof.id
    AND order_item_id=NEW.order_item_id AND batch_id=NEW.batch_id AND action IN ('RETURN','RETURN_WASTE');
 IF already+NEW.quantity>(line->>'quantity')::numeric THEN RAISE EXCEPTION 'External return exceeds verified quantity'; END IF;
 SELECT quantity INTO issued FROM public.inventory_issues WHERE parcel_id=pid AND order_item_id=NEW.order_item_id AND batch_id=NEW.batch_id;
 SELECT coalesce(sum(quantity),0) INTO already FROM public.inventory_movements WHERE order_item_id=NEW.order_item_id AND batch_id=NEW.batch_id AND action IN ('RETURN','RETURN_WASTE');
 IF issued IS NULL OR already+NEW.quantity>issued THEN RAISE EXCEPTION 'External return exceeds actual issue'; END IF;
 NEW.created_at:=clock_timestamp() AT TIME ZONE 'UTC';RETURN NEW;
END $$;
DO $$ BEGIN
 IF to_regclass('public.inventory_movements') IS NOT NULL THEN
  DROP TRIGGER IF EXISTS protect_external_return_movement ON public.inventory_movements;
  CREATE TRIGGER protect_external_return_movement BEFORE INSERT OR UPDATE OR DELETE ON public.inventory_movements FOR EACH ROW EXECUTE FUNCTION public.protect_external_return_movement();
  DROP TRIGGER IF EXISTS external_inventory_movement_truncate ON public.inventory_movements;
  CREATE TRIGGER external_inventory_movement_truncate BEFORE TRUNCATE ON public.inventory_movements FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_claim_truncate();
  REVOKE ALL ON public.inventory_movements FROM PUBLIC,flower_commercial_api;
  GRANT SELECT,INSERT ON public.inventory_movements TO flower_commercial_api;
 END IF;
END $$;
REVOKE ALL ON FUNCTION public.protect_external_return_movement() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_return_movement() TO flower_commercial_api;
REVOKE ALL ON public.external_documents,public.external_claim_events FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.external_documents,public.external_claim_events TO flower_commercial_api;
GRANT USAGE,SELECT ON SEQUENCE public.external_claim_events_id_seq TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_claim_document(),public.protect_external_claim(),public.reject_external_claim_truncate() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_claim_document(),public.protect_external_claim(),public.reject_external_claim_truncate() TO flower_commercial_api;
COMMIT;
