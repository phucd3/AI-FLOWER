BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1722);
DO $$
BEGIN
 IF (SELECT count(*) FROM public.commercial_provenance)<>1
    OR NOT EXISTS(SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
 THEN RAISE EXCEPTION 'Shipping funding reversal requires a TEST database'; END IF;
END $$;
LOCK TABLE public.external_claim_events,public.financial_cases,public.seller_settlements IN ACCESS EXCLUSIVE MODE;
CREATE FUNCTION public.external_shipping_grant_remaining(pid integer, excluding varchar)
RETURNS numeric LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
    SELECT coalesce((SELECT (snapshot->>'platform_funded_vnd')::numeric
                      FROM public.shipping_voucher_order_allocations WHERE parcel_id=pid),0)
      - coalesce((SELECT sum((details->>'platform_freight_reversal_vnd')::numeric)
                   FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND'
                     AND status IN ('PENDING','APPLIED') AND id IS DISTINCT FROM excluding),0);
$$;
REVOKE ALL ON FUNCTION public.external_shipping_grant_remaining(integer,varchar) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.external_shipping_grant_remaining(integer,varchar) TO flower_commercial_api;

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
 IF (SELECT coalesce(sum((c.details->>'platform_freight_reversal_vnd')::numeric),0)
      FROM public.financial_cases c WHERE c.parcel_id=resolution.parcel_id AND c.kind='REFUND' AND c.status='APPLIED'
        AND c.details->>'external_resolution_id'=resolution.id::text)
      IS DISTINCT FROM coalesce((resolution.details->>'platform_freight_reversal_vnd')::numeric,0)
 THEN RETURN false; END IF;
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
   WHEN 'RESOLVE' THEN ARRAY['outcome','responsibility','goods_vnd','freight_vnd','document_ids','refund_units','platform_freight_reversal_vnd'] END;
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
  IF NEW.details::jsonb ? 'platform_freight_reversal_vnd' THEN
   IF NEW.details->>'outcome' IS DISTINCT FROM 'REFUND_AUTHORIZED'
      OR json_typeof(NEW.details->'platform_freight_reversal_vnd') IS DISTINCT FROM 'number'
      OR (NEW.details->>'platform_freight_reversal_vnd') !~ '^[1-9][0-9]*$'
      OR (NEW.details->>'platform_freight_reversal_vnd')::numeric > least(100000000,public.external_shipping_grant_remaining(NEW.parcel_id,NULL))
      OR NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=NEW.parcel_id AND action='HANDOFF')
   THEN RAISE EXCEPTION 'Shipping funding reversal requires original grant and handoff'; END IF;
  END IF;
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
        AND ((NEW.details->>'goods_vnd')::numeric+(NEW.details->>'freight_vnd')::numeric>0 OR jsonb_array_length(coalesce(NEW.details::jsonb->'refund_units','[]'))>0
             OR NEW.details::jsonb ? 'platform_freight_reversal_vnd')))
  THEN RAISE EXCEPTION 'Refund authorization exceeds paid goods/freight'; END IF;
 END IF;
 NEW.created_at:=clock_timestamp();RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.protect_external_finance() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE pid integer; oid integer; goods numeric; fee numeric; commission numeric; buyer integer; actor integer;
        seller_user integer; a numeric; b numeric; recovery numeric; other_goods numeric; other_freight numeric; entitlement numeric; funding numeric; reversed numeric;
        grant_reversal numeric:=0; resolution public.external_claim_events; root public.external_claim_events; prior public.financial_cases;
BEGIN
 IF TG_TABLE_NAME='seller_settlements' THEN
  IF TG_OP<>'INSERT' THEN
   IF EXISTS(SELECT FROM public.seller_orders WHERE id=OLD.seller_order_id AND fulfillment_method='EXTERNAL') THEN RAISE EXCEPTION 'Carrier settlement history is append-only'; END IF;
   IF TG_OP='DELETE' THEN RETURN OLD; END IF;
  END IF;
  pid:=NEW.seller_order_id;
 ELSE pid:=NEW.parcel_id; END IF;
 IF NOT EXISTS(SELECT FROM public.seller_orders WHERE id=pid AND fulfillment_method='EXTERNAL') THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='seller_settlements' AND TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Carrier settlement history is append-only'; END IF;
 SELECT s.order_id,s.subtotal,x.freight_vnd,s.commission_amount,o.customer_id,v.user_id
 INTO oid,goods,fee,commission,buyer,seller_user FROM public.seller_orders s
 JOIN public.external_shipments x ON x.parcel_id=s.id JOIN public.orders o ON o.id=s.order_id
 JOIN public.sellers v ON v.id=s.seller_id JOIN public.commercial_order_origin origin ON origin.order_id=o.id
 WHERE s.id=pid AND o.delivery_type='EXTERNAL' AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1;
 IF oid IS NULL THEN RAISE EXCEPTION 'Carrier finance requires original TEST provenance'; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Fresh READ COMMITTED carrier finance proof required' USING ERRCODE='PCR01'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 IF NOT EXISTS(SELECT FROM public.payments p JOIN public.orders o ON o.id=p.order_id
   JOIN public.external_payment_attempts a ON a.order_id=o.id AND a.provider='PAYOS'
   JOIN public.external_payment_receipts r ON r.attempt_id=a.id AND r.provider=a.provider
   WHERE o.id=oid AND p.method='PAYOS' AND p.paid_at IS NOT NULL AND p.amount=o.total_amount
     AND a.status='PAID' AND a.amount_vnd=p.amount AND r.amount_vnd=p.amount AND r.disposition='APPLIED'
     AND r.transaction_id=a.provider_transaction_id AND p.transaction_code='PAYOS-'||a.reference)
 THEN RAISE EXCEPTION 'Original verified carrier payOS capture required'; END IF;
 IF TG_TABLE_NAME='seller_settlements' THEN
  NEW.created_at:=timezone('UTC',clock_timestamp());
  actor:=NEW.reviewed_by;
  IF EXISTS(SELECT FROM public.external_claim_events c WHERE c.parcel_id=pid AND c.action='RESOLVE'
          AND c.details::jsonb ? 'platform_freight_reversal_vnd')
     AND NOT EXISTS(SELECT FROM pg_proc f WHERE f.oid=to_regprocedure('public.external_claim_root_closed(integer)')
          AND strpos(f.prosrc,'platform_freight_reversal_vnd')>0)
  THEN RAISE EXCEPTION 'Shipping grant closure invariant missing; hold settlement'; END IF;
  IF NEW.custody<>'PLATFORM' OR NEW.goods<>goods OR NEW.commission<>commission OR NEW.shipping_charge<>fee
     OR NEW.shipping_cost<0 OR NEW.shipping_cost::text IN ('NaN','Infinity','-Infinity') OR trunc(NEW.shipping_cost)<>NEW.shipping_cost
     OR NEW.seller_net<0 OR NEW.seller_net::text IN ('NaN','Infinity','-Infinity') OR trunc(NEW.seller_net)<>NEW.seller_net
     OR NEW.credit<0 OR NEW.credit::text IN ('NaN','Infinity','-Infinity') OR trunc(NEW.credit)<>NEW.credit
     OR NOT EXISTS(SELECT FROM public.external_documents WHERE id=substring(NEW.evidence_ref FROM 14) AND parcel_id=pid AND NEW.evidence_ref ~ '^external-doc:[0-9a-f]{32}$')
     OR NOT EXISTS(SELECT FROM public.seller_orders WHERE id=pid AND status='DELIVERED')
     OR NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND actor_id=buyer AND action IN ('RECEIVE','RECEIVE_DISPUTED'))
     OR EXISTS(SELECT FROM public.financial_cases WHERE parcel_id=pid AND status='PENDING')
     OR EXISTS(SELECT FROM public.external_claim_events WHERE parcel_id=pid AND action='OPEN' AND NOT public.external_claim_root_closed(id))
     OR EXISTS(SELECT FROM public.external_shipment_events e WHERE e.parcel_id=pid AND e.action='DISPUTE' AND NOT EXISTS(SELECT FROM public.external_claim_events c WHERE c.dispute_event_id=e.id AND c.action='OPEN'))
  THEN RAISE EXCEPTION 'Carrier settlement requires verified receipt, private invoice and no outstanding claim'; END IF;
  SELECT coalesce(sum(v.platform_vnd),0) INTO funding FROM public.commercial_voucher_item_funding v JOIN public.order_items i ON i.id=v.order_item_id JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=pid;
  SELECT funding+coalesce(sum(l.discount_vnd),0) INTO funding FROM public.commercial_loyalty_item_discount l JOIN public.order_items i ON i.id=l.order_item_id JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=pid;
  SELECT coalesce(sum((details->>'seller_share')::numeric+coalesce((outcome->>'platform_subsidy_reversed_vnd')::numeric,0)-coalesce((outcome->>'subsidy_commission_relief_vnd')::numeric,0)),0) INTO reversed FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status='APPLIED';
  entitlement:=goods+funding-commission-reversed;
  IF NEW.seller_net IS DISTINCT FROM entitlement THEN RAISE EXCEPTION 'Carrier Seller net exceeds immutable goods entitlement'; END IF;
  SELECT coalesce(sum((details->>'seller_freight_share')::numeric),0) INTO recovery FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status='APPLIED';
  SELECT recovery+coalesce(sum((details->>'platform_freight_reversal_vnd')::numeric),0) INTO recovery
    FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status='APPLIED';
  IF NEW.credit IS DISTINCT FROM NEW.seller_net+fee-recovery+coalesce((SELECT (snapshot->>'platform_funded_vnd')::numeric
       FROM public.shipping_voucher_order_allocations WHERE parcel_id=pid),0) OR NEW.credit>0 AND NOT EXISTS(
     SELECT FROM public.wallet_transactions t JOIN public.wallets w ON w.id=t.wallet_id
     WHERE t.id=NEW.ledger_id AND w.user_id=seller_user AND t.tx_type='SELLER_SETTLEMENT' AND t.reference_id=pid::text
       AND t.status='COMPLETED' AND t.amount=NEW.credit AND t.idempotency_key='SELLER_SETTLEMENT:'||pid::text)
     OR NEW.credit=0 AND NEW.ledger_id IS NOT NULL THEN RAISE EXCEPTION 'Carrier payable and settlement ledger mismatch'; END IF;
 ELSE
  actor:=CASE WHEN TG_OP='INSERT' THEN NEW.submitted_by ELSE NEW.reviewed_by END;
  IF NEW.kind='SHIPPING' THEN RAISE EXCEPTION 'Carrier expense belongs to Seller, not Customer or platform'; END IF;
  IF TG_OP='UPDATE' AND ROW(OLD.id,OLD.parcel_id,OLD.kind,OLD.request_key,OLD.submitted_by,OLD.reason_code,OLD.evidence_ref,OLD.details::jsonb,OLD.created_at)
      IS DISTINCT FROM ROW(NEW.id,NEW.parcel_id,NEW.kind,NEW.request_key,NEW.submitted_by,NEW.reason_code,NEW.evidence_ref,NEW.details::jsonb,NEW.created_at)
  THEN RAISE EXCEPTION 'Carrier financial approval intent is immutable'; END IF;
  IF TG_OP='INSERT' AND (NEW.status<>'PENDING'  OR NEW.movement_ref IS NOT NULL OR NEW.outcome IS NOT NULL OR NEW.reviewed_at IS NOT NULL OR NEW.reviewed_by IS NOT NULL) THEN RAISE EXCEPTION 'Carrier finance starts with an unreviewed pending case'; END IF;
  IF NEW.kind='REFUND' THEN
   IF json_typeof(NEW.details) IS DISTINCT FROM 'object' OR EXISTS(SELECT FROM jsonb_object_keys(NEW.details::jsonb) k WHERE NOT k=ANY(ARRAY['goods','freight','seller_share','seller_freight_share','channel','funded_by','cancel_unfulfilled','external_resolution_id','refund_lines','unit_allocation','platform_freight_reversal_vnd'])) THEN RAISE EXCEPTION 'Unexpected carrier refund intent field'; END IF;
   IF NEW.details->>'channel' IS DISTINCT FROM 'PAYOS' OR NEW.details->>'funded_by' IS DISTINCT FROM 'PLATFORM'
      OR coalesce(NEW.details->>'goods','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'freight','') !~ '^[0-9]+([.]0+)?$'
      OR coalesce(NEW.details->>'seller_share','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'seller_freight_share','') !~ '^[0-9]+([.]0+)?$'
   THEN RAISE EXCEPTION 'Carrier refund requires whole VND original-channel allocation'; END IF;
   IF NEW.details::jsonb ? 'platform_freight_reversal_vnd' THEN
    IF NEW.details->>'cancel_unfulfilled'='true' OR json_typeof(NEW.details->'platform_freight_reversal_vnd') IS DISTINCT FROM 'number'
       OR (NEW.details->>'platform_freight_reversal_vnd') !~ '^[1-9][0-9]*$'
    THEN RAISE EXCEPTION 'Separate shipping funding reversal requires whole VND and post-handoff case'; END IF;
    grant_reversal:=(NEW.details->>'platform_freight_reversal_vnd')::numeric;
    IF grant_reversal > least(100000000,public.external_shipping_grant_remaining(pid,NEW.id))
    THEN RAISE EXCEPTION 'Shipping funding reversal exceeds remaining grant'; END IF;
   END IF;
   a:=(NEW.details->>'goods')::numeric;b:=(NEW.details->>'freight')::numeric;
   SELECT coalesce(sum((details->>'goods')::numeric),0),coalesce(sum((details->>'freight')::numeric),0)
   INTO other_goods,other_freight FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id;
   IF (a+b<=0 AND grant_reversal=0 AND jsonb_array_length(coalesce(NEW.details::jsonb->'unit_allocation','[]'))=0) OR a+other_goods>goods OR b+other_freight>fee THEN RAISE EXCEPTION 'Carrier refund exceeds collected parcel funds'; END IF;
   IF NEW.details->>'cancel_unfulfilled'='true' THEN
    IF a<>goods OR b<>fee OR (NEW.details->>'seller_share')::numeric<>0 OR (NEW.details->>'seller_freight_share')::numeric<>0
      OR EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND action='HANDOFF')
      OR EXISTS(SELECT FROM public.seller_settlements WHERE seller_order_id=pid)
      OR EXISTS(SELECT FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id)
    THEN RAISE EXCEPTION 'Carrier pre-handoff cancellation requires full goods and freight refund'; END IF;
   ELSE
    IF NOT coalesce(public.check_external_refund_units(pid,NEW.id,NEW.details::jsonb),false) OR (NEW.details->>'seller_freight_share')::numeric<>b
       OR NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND action='HANDOFF')
    THEN RAISE EXCEPTION 'Only evidence-bound carrier freight refunds are qualified'; END IF;
    SELECT * INTO resolution FROM public.external_claim_events WHERE id::text=NEW.details->>'external_resolution_id'
      AND parcel_id=pid AND action='RESOLVE' AND details->>'outcome'='REFUND_AUTHORIZED';
    IF resolution.id IS NULL OR a>(resolution.details->>'goods_vnd')::numeric OR b>(resolution.details->>'freight_vnd')::numeric THEN RAISE EXCEPTION 'Carrier refund resolution missing or exceeded'; END IF;
    IF EXISTS(SELECT FROM jsonb_array_elements(coalesce(NEW.details::jsonb->'unit_allocation','[]')) u WHERE (u->>'quantity')::numeric+coalesce((
      SELECT sum((v->>'quantity')::numeric) FROM public.financial_cases c CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.details::jsonb->'unit_allocation','[]')) v
      WHERE c.parcel_id=pid AND c.id<>NEW.id AND c.kind='REFUND' AND c.status IN ('PENDING','APPLIED') AND c.details->>'external_resolution_id'=resolution.id::text AND v->>'item_id'=u->>'item_id'),0)>coalesce((SELECT (q->>'quantity')::numeric FROM jsonb_array_elements(coalesce(resolution.details::jsonb->'refund_units','[]')) q WHERE q->>'order_item_id'=u->>'item_id'),0)) THEN RAISE EXCEPTION 'Refund units exceed exact Admin authorization'; END IF;
    SELECT coalesce(sum((details->>'freight')::numeric),0) INTO recovery FROM public.financial_cases
      WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id AND details->>'external_resolution_id'=resolution.id::text;
    IF b+recovery>(resolution.details->>'freight_vnd')::numeric THEN RAISE EXCEPTION 'Carrier refund authorization exceeded'; END IF;
    IF grant_reversal > 0 AND grant_reversal+coalesce((
       SELECT sum((details->>'platform_freight_reversal_vnd')::numeric) FROM public.financial_cases
        WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id
          AND details->>'external_resolution_id'=resolution.id::text
    ),0) > coalesce((resolution.details->>'platform_freight_reversal_vnd')::numeric,0)
    THEN RAISE EXCEPTION 'Shipping funding reversal exceeds claim authorization'; END IF;
   END IF;
   IF NEW.status='REJECTED' AND EXISTS(SELECT FROM public.external_refund_verifications WHERE case_id=NEW.id) THEN RAISE EXCEPTION 'Verified execution cannot release reservation as rejected'; END IF;
   IF NEW.status='REJECTED' AND EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.id AND action IN ('PROCESSING','UNKNOWN')) AND NOT EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.id AND action='FAILED_VERIFIED') THEN RAISE EXCEPTION 'Uncertain refund keeps its reservation'; END IF;
   IF NEW.status='APPLIED' AND EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.id AND action='FAILED_VERIFIED') THEN RAISE EXCEPTION 'Verified failure cannot become successful execution'; END IF;
   IF NEW.status='APPLIED' THEN NEW.reviewed_at:=timezone('UTC',clock_timestamp()); END IF;
   IF NEW.status='APPLIED' AND NEW.details::jsonb ? 'unit_allocation' THEN
    SELECT coalesce(sum((v->>'platform_voucher_vnd')::numeric+(v->>'loyalty_vnd')::numeric),0),coalesce(sum((v->>'funding_commission_vnd')::numeric),0)
     INTO funding,reversed FROM jsonb_array_elements(NEW.details::jsonb->'unit_allocation') v;
    IF (NEW.outcome->>'platform_subsidy_reversed_vnd')::numeric IS DISTINCT FROM funding
      OR (NEW.outcome->>'subsidy_commission_relief_vnd')::numeric IS DISTINCT FROM reversed
      OR (NEW.outcome->>'points_subsidy_reversed_vnd')::numeric IS DISTINCT FROM (SELECT coalesce(sum((v->>'loyalty_vnd')::numeric),0) FROM jsonb_array_elements(NEW.details::jsonb->'unit_allocation') v)
    THEN RAISE EXCEPTION 'Executed refund economics do not match checkout unit plan'; END IF;
    IF EXISTS(SELECT FROM jsonb_array_elements(NEW.details::jsonb->'unit_allocation') v WHERE NOT EXISTS(
      SELECT FROM public.commercial_voucher_funding_refunds f WHERE f.case_id=NEW.id AND f.order_item_id=(v->>'item_id')::integer
      AND f.goods_vnd=(v->>'cash_vnd')::numeric AND f.seller_vnd=(v->>'budget_seller_vnd')::numeric AND f.platform_vnd=(v->>'budget_platform_vnd')::numeric))
    THEN RAISE EXCEPTION 'Voucher budget restoration differs from approved unit allocation'; END IF;
    IF coalesce((NEW.outcome->>'platform_freight_reversal_vnd')::numeric,0) IS DISTINCT FROM grant_reversal
    THEN RAISE EXCEPTION 'Applied shipping funding reversal does not agree with approved intent'; END IF;
    recovery:=(NEW.details->>'seller_share')::numeric+funding-reversed+(NEW.details->>'seller_freight_share')::numeric+grant_reversal;
    IF NOT EXISTS(SELECT FROM public.seller_settlements WHERE seller_order_id=pid) THEN recovery:=0; END IF;
    SELECT coalesce(sum(t.amount),0) INTO a FROM public.wallet_transactions t JOIN public.wallets w ON w.id=t.wallet_id
      WHERE t.tx_type='SELLER_REFUND_RECOVERY' AND t.reference_id=NEW.id AND t.status='COMPLETED' AND w.user_id=seller_user;
    SELECT coalesce(sum(amount),0) INTO b FROM public.seller_obligation_entries WHERE parcel_id=pid AND kind='REFUND' AND source_ref=NEW.id;
    IF a+b<>recovery OR a<0 OR b<0 OR (NEW.outcome->>'recovered_from_wallet')::numeric IS DISTINCT FROM a OR (NEW.outcome->>'refund_debt')::numeric IS DISTINCT FROM b
    THEN RAISE EXCEPTION 'Refund recovery ledger and Seller obligation mismatch'; END IF;
    a:=(NEW.details->>'goods')::numeric;b:=(NEW.details->>'freight')::numeric;
   END IF;
   IF NEW.status='APPLIED' AND (NEW.reviewed_at IS NULL OR NEW.reviewed_by IS NULL
       OR NOT EXISTS(SELECT FROM public.seller_finance_events e JOIN public.users u ON u.id=e.actor_id WHERE e.subject_type='RECONCILE' AND e.subject_id=NEW.id AND e.action='APPROVED' AND e.actor_id=NEW.reviewed_by AND u.role='ADMIN' AND u.status='ACTIVE')
       OR (a+b>0 AND NOT EXISTS(SELECT FROM public.external_refund_verifications v JOIN public.payments p ON p.id=v.payment_id
         WHERE v.case_id=NEW.id AND p.order_id=oid AND v.movement_ref=NEW.movement_ref AND v.amount_vnd=a+b
          AND v.case_details=NEW.details::jsonb AND v.proof_sha256=NEW.outcome->>'proof_sha256' AND v.verified_by=NEW.reviewed_by))
       OR (a+b=0 AND NEW.movement_ref IS NOT NULL) OR NEW.outcome->>'refund_destination' IS DISTINCT FROM 'ORIGINAL'
       OR (NEW.outcome->>'amount')::numeric IS DISTINCT FROM a+b
       OR (a+b>0 AND coalesce(NEW.outcome->>'proof_sha256','') !~ '^[0-9a-f]{64}$'))
   THEN RAISE EXCEPTION 'Original-channel refund movement and private proof required'; END IF;
  END IF;
 END IF;
 IF NOT EXISTS(SELECT FROM public.users WHERE id=actor AND role='ADMIN' AND status='ACTIVE')
    OR (SELECT count(*) FROM public.users WHERE role='ADMIN')<>1 THEN RAISE EXCEPTION 'Active Single Admin financial actor required'; END IF;
 RETURN NEW;
END $$;
COMMIT;
