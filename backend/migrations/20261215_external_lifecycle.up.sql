-- Commercial TEST only. Carrier reports never create Driver/cash/settlement records.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
CREATE TABLE IF NOT EXISTS public.external_shipment_events (
 id serial PRIMARY KEY,
 parcel_id integer NOT NULL REFERENCES public.external_shipments(parcel_id),
 actor_id integer NOT NULL REFERENCES public.users(id),
 revision integer NOT NULL CHECK(revision>0),
 action varchar(24) NOT NULL CHECK(action IN ('CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED','RECEIVE','RECEIVE_DISPUTED','DISPUTE')),
 state varchar(24) NOT NULL,
 reason varchar(1000) NOT NULL CHECK(length(btrim(reason)) BETWEEN 5 AND 1000),
 carrier varchar(8),tracking_code varchar(60),receipt_json json,
 idempotency_key varchar(80) NOT NULL CHECK(idempotency_key ~ '^[A-Za-z0-9_.:-]{12,80}$'),
 request_fingerprint varchar(64) NOT NULL CHECK(request_fingerprint ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT uq_external_event_revision UNIQUE(parcel_id,revision),
 CONSTRAINT uq_external_event_actor_key UNIQUE(actor_id,idempotency_key),
 CONSTRAINT ck_external_event_tracking CHECK(
   (action='HANDOFF' AND carrier IN ('SPX','GHTK','GHN','JT') AND tracking_code ~ '^[A-Z0-9][A-Z0-9-]{4,59}$')
   OR (action<>'HANDOFF' AND carrier IS NULL AND tracking_code IS NULL)),
 CONSTRAINT ck_external_event_receipt CHECK((action IN ('RECEIVE','RECEIVE_DISPUTED'))=(receipt_json IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_external_shipment_events_parcel_id ON public.external_shipment_events(parcel_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_external_tracking ON public.external_shipment_events(carrier,tracking_code) WHERE action='HANDOFF';
-- Applicable original capture with per-parcel remaining entitlement; another Shop's refund cannot freeze this parcel.
CREATE OR REPLACE FUNCTION public.external_verified_funds(oid integer,pid integer) RETURNS boolean
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,public AS $$
DECLARE paid numeric; payment_state text; total_refund numeric; parcel_refund numeric; parcel_paid numeric;
BEGIN
 SELECT p.amount,p.status,s.subtotal+x.freight_vnd INTO paid,payment_state,parcel_paid
 FROM public.orders o JOIN public.payments p ON p.order_id=o.id JOIN public.seller_orders s ON s.order_id=o.id
 JOIN public.external_shipments x ON x.parcel_id=s.id
 WHERE o.id=oid AND s.id=pid AND p.method='PAYOS' AND p.amount=o.total_amount AND p.paid_at IS NOT NULL
   AND o.payment_status=p.status AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED') AND s.status<>'CANCELLED';
 IF paid IS NULL THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM public.financial_cases c JOIN public.seller_orders s ON s.id=c.parcel_id
    WHERE s.order_id=oid AND c.kind='REFUND' AND c.status='APPLIED'
      AND (c.details->>'channel' IS DISTINCT FROM 'PAYOS' OR c.details->>'funded_by' IS DISTINCT FROM 'PLATFORM'
        OR ((c.details->>'goods')::numeric+(c.details->>'freight')::numeric>0 AND c.movement_ref IS NULL) OR c.outcome->>'refund_destination' IS DISTINCT FROM 'ORIGINAL'
        OR coalesce(c.details->>'goods','') !~ '^[0-9]+([.]0+)?$' OR coalesce(c.details->>'freight','') !~ '^[0-9]+([.]0+)?$'))
 THEN RETURN false; END IF;
 SELECT coalesce(sum((c.details->>'goods')::numeric+(c.details->>'freight')::numeric),0),
   coalesce(sum((c.details->>'goods')::numeric+(c.details->>'freight')::numeric) FILTER(WHERE c.parcel_id=pid),0)
 INTO total_refund,parcel_refund FROM public.financial_cases c JOIN public.seller_orders s ON s.id=c.parcel_id
 WHERE s.order_id=oid AND c.kind='REFUND' AND c.status='APPLIED';
 RETURN total_refund<=paid AND payment_state=(CASE WHEN total_refund=0 THEN 'PAID' WHEN total_refund=paid THEN 'REFUNDED' ELSE 'PARTIALLY_REFUNDED' END)
   AND (parcel_refund<parcel_paid OR EXISTS(SELECT FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=pid AND i.quantity>coalesce((SELECT sum((u->>'quantity')::numeric) FROM public.financial_cases c CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.details::jsonb->'unit_allocation','[]')) u WHERE c.parcel_id=pid AND c.kind='REFUND' AND c.status='APPLIED' AND u->>'item_id'=i.id::text),0))) AND NOT EXISTS(SELECT FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status='PENDING');
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION public.external_verified_funds(integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.external_verified_funds(integer,integer) TO flower_commercial_api;
-- Physical receipt means the remaining original handoff units, excluding
-- only genuine recorded/verified returns. A cash refund is never stock proof.
CREATE OR REPLACE FUNCTION public.external_receipt_units(pid integer)
RETURNS TABLE(order_item_id integer,quantity bigint) LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog AS $$
BEGIN
 IF to_regclass('public.external_nonbatch_returns') IS NOT NULL THEN
  RETURN QUERY EXECUTE $q$
   SELECT i.id,(i.quantity-coalesce(r.quantity,0)-coalesce(n.quantity,0))::bigint FROM public.order_items i
   JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id
   LEFT JOIN LATERAL(SELECT sum(m.quantity) quantity FROM public.inventory_movements m
     JOIN public.external_claim_events v ON v.id=m.external_inspection_event_id AND v.parcel_id=s.id AND v.action='VERIFY_RETURN'
     JOIN public.inventory_issues x ON x.order_item_id=m.order_item_id AND x.batch_id=m.batch_id AND x.parcel_id=s.id
     WHERE m.order_item_id=i.id AND m.action IN ('RETURN','RETURN_WASTE')) r ON true
   LEFT JOIN LATERAL(SELECT sum(p.quantity) quantity FROM public.external_nonbatch_returns p
     JOIN public.external_claim_events v ON v.id=p.inspection_event_id AND v.parcel_id=s.id AND v.action='VERIFY_RETURN' WHERE p.order_item_id=i.id) n ON true
   WHERE s.id=$1 AND i.quantity>coalesce(r.quantity,0)+coalesce(n.quantity,0) ORDER BY i.id$q$ USING pid;
 ELSIF to_regclass('public.inventory_movements') IS NOT NULL AND to_regclass('public.external_claim_events') IS NOT NULL
   AND EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.inventory_movements') AND attname='external_inspection_event_id' AND NOT attisdropped) THEN
  RETURN QUERY EXECUTE $q$
   SELECT i.id,(i.quantity-coalesce(r.quantity,0))::bigint FROM public.order_items i
   JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id
   LEFT JOIN LATERAL(SELECT sum(m.quantity) quantity FROM public.inventory_movements m
     JOIN public.external_claim_events v ON v.id=m.external_inspection_event_id AND v.parcel_id=s.id AND v.action='VERIFY_RETURN'
     JOIN public.inventory_issues x ON x.order_item_id=m.order_item_id AND x.batch_id=m.batch_id AND x.parcel_id=s.id
     WHERE m.order_item_id=i.id AND m.action IN ('RETURN','RETURN_WASTE')) r ON true
   WHERE s.id=$1 AND i.quantity>coalesce(r.quantity,0) ORDER BY i.id$q$ USING pid;
 ELSE
  RETURN QUERY SELECT i.id,i.quantity::bigint FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id WHERE s.id=pid ORDER BY i.id;
 END IF;
END $$;
REVOKE ALL ON FUNCTION public.external_receipt_units(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.external_receipt_units(integer) TO flower_commercial_api;

CREATE OR REPLACE FUNCTION public.protect_external_lifecycle() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE oid integer; buyer integer; seller_user integer; current_state text; prev integer; target text; snapshot_carrier text; handoff integer;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'External lifecycle history is append-only'; END IF;
 SELECT s.order_id,o.customer_id,v.user_id,x.snapshot->'tariff'->>'carrier'
 INTO oid,buyer,seller_user,snapshot_carrier
 FROM public.seller_orders s JOIN public.orders o ON o.id=s.order_id
 JOIN public.sellers v ON v.id=s.seller_id JOIN public.external_shipments x ON x.parcel_id=s.id
 JOIN public.commercial_order_origin origin ON origin.order_id=o.id
 WHERE s.id=NEW.parcel_id AND s.fulfillment_method='EXTERNAL' AND o.delivery_type='EXTERNAL'
   AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1;
 IF oid IS NULL THEN RAISE EXCEPTION 'External TEST order required'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.actor_id AND status='ACTIVE'
    AND ((NEW.action IN ('RECEIVE','RECEIVE_DISPUTED','DISPUTE') AND id=buyer AND role='CUSTOMER')
     OR (NEW.action NOT IN ('RECEIVE','RECEIVE_DISPUTED','DISPUTE') AND id=seller_user AND role='SELLER')))
 THEN RAISE EXCEPTION 'External event owner/role mismatch'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.payments p JOIN public.orders o ON o.id=p.order_id
    JOIN public.external_payment_attempts a ON a.order_id=o.id AND a.provider='PAYOS'
    JOIN public.external_payment_receipts r ON r.attempt_id=a.id AND r.provider=a.provider
    WHERE o.id=oid AND o.status<>'CANCELLED' AND public.external_verified_funds(oid,NEW.parcel_id) AND p.method='PAYOS' AND p.status=o.payment_status
      AND p.amount=o.total_amount AND p.paid_at IS NOT NULL AND a.status='PAID' AND a.amount_vnd=p.amount
      AND r.amount_vnd=p.amount AND r.disposition='APPLIED' AND r.transaction_id=a.provider_transaction_id
      AND p.transaction_code='PAYOS-'||a.reference)
    OR EXISTS(SELECT 1 FROM public.seller_orders WHERE id=NEW.parcel_id AND status='CANCELLED')
    OR EXISTS(SELECT 1 FROM public.financial_cases WHERE parcel_id=NEW.parcel_id AND status='PENDING')
 THEN RAISE EXCEPTION 'Verified applicable prepaid capture without pending case required'; END IF;
 SELECT revision,state INTO prev,current_state FROM public.external_shipment_events
 WHERE parcel_id=NEW.parcel_id ORDER BY revision DESC LIMIT 1;
 IF prev IS NULL THEN prev:=0;current_state:='AWAITING_CONFIRMATION'; END IF;
 IF NEW.revision<>prev+1 THEN RAISE EXCEPTION 'External lifecycle revision conflict'; END IF;
 target:=CASE
  WHEN NEW.action='CONFIRM' AND current_state='AWAITING_CONFIRMATION' THEN 'CONFIRMED'
  WHEN NEW.action='PREPARE' AND current_state='CONFIRMED' THEN 'PREPARING'
  WHEN NEW.action='PACK' AND current_state='PREPARING' THEN 'PACKED'
  WHEN NEW.action='HANDOFF' AND current_state='PACKED' THEN 'IN_TRANSIT'
  WHEN NEW.action='REPORT_DELIVERED' AND current_state IN ('IN_TRANSIT','DELIVERY_FAILED') THEN 'DELIVERY_REPORTED'
  WHEN NEW.action='REPORT_FAILED' AND current_state IN ('IN_TRANSIT','DELIVERY_REPORTED') THEN 'DELIVERY_FAILED'
  WHEN NEW.action='REPORT_RETURNED' AND current_state IN ('IN_TRANSIT','DELIVERY_FAILED','DELIVERY_REPORTED') THEN 'RETURN_REPORTED'
  WHEN NEW.action='RECEIVE' AND current_state IN ('IN_TRANSIT','DELIVERY_REPORTED','DELIVERY_FAILED') THEN 'RECEIVED'
  WHEN NEW.action='RECEIVE_DISPUTED' AND current_state='DISPUTED' AND NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=NEW.parcel_id AND action IN ('RECEIVE','RECEIVE_DISPUTED')) THEN 'DISPUTED'
  WHEN NEW.action='DISPUTE' AND current_state IN ('IN_TRANSIT','DELIVERY_REPORTED','DELIVERY_FAILED','RETURN_REPORTED','RECEIVED') THEN 'DISPUTED'
  ELSE NULL END;
 IF target IS NULL OR NEW.state IS DISTINCT FROM target THEN RAISE EXCEPTION 'External lifecycle transition invalid'; END IF;
 IF NEW.action='HANDOFF' AND (NEW.carrier IS DISTINCT FROM snapshot_carrier OR NEW.tracking_code IS NULL OR NEW.tracking_code !~ '^[A-Z0-9][A-Z0-9-]{4,59}$')
    OR NEW.action<>'HANDOFF' AND (NEW.carrier IS NOT NULL OR NEW.tracking_code IS NOT NULL)
 THEN RAISE EXCEPTION 'Carrier/tracking differs from checkout handoff contract'; END IF;
 IF NEW.action IN ('RECEIVE','RECEIVE_DISPUTED') THEN
  SELECT id INTO handoff FROM public.external_shipment_events WHERE parcel_id=NEW.parcel_id AND action='HANDOFF';
  IF json_typeof(NEW.receipt_json->'handoff_event_id') IS DISTINCT FROM 'number'
      OR (NEW.receipt_json->>'handoff_event_id')::numeric IS DISTINCT FROM handoff
      OR json_typeof(NEW.receipt_json->'lines') IS DISTINCT FROM 'array' OR json_array_length(NEW.receipt_json->'lines')=0
  THEN RAISE EXCEPTION 'Exact external handoff receipt required'; END IF;
  IF EXISTS(SELECT 1 FROM json_array_elements(NEW.receipt_json->'lines') line
      WHERE json_typeof(line->'order_item_id') IS DISTINCT FROM 'number' OR json_typeof(line->'quantity') IS DISTINCT FROM 'number'
         OR (line->>'order_item_id') !~ '^[1-9][0-9]*$' OR (line->>'quantity') !~ '^[1-9][0-9]*$')
     OR (SELECT count(*) FROM json_array_elements(NEW.receipt_json->'lines'))<>
        (SELECT count(DISTINCT line->>'order_item_id') FROM json_array_elements(NEW.receipt_json->'lines') line)
     OR EXISTS(SELECT 1 FROM (
       (SELECT r.order_item_id::numeric,r.quantity::numeric FROM public.external_receipt_units(NEW.parcel_id) r
        EXCEPT SELECT (line->>'order_item_id')::numeric,(line->>'quantity')::numeric FROM json_array_elements(NEW.receipt_json->'lines') line)
       UNION ALL
       (SELECT (line->>'order_item_id')::numeric,(line->>'quantity')::numeric FROM json_array_elements(NEW.receipt_json->'lines') line
        EXCEPT SELECT r.order_item_id::numeric,r.quantity::numeric FROM public.external_receipt_units(NEW.parcel_id) r)
      ) different)
  THEN RAISE EXCEPTION 'Receipt quantities differ from purchased lines'; END IF;
 END IF;
 NEW.created_at:=clock_timestamp();
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_lifecycle ON public.external_shipment_events;
CREATE TRIGGER protect_external_lifecycle BEFORE INSERT OR UPDATE OR DELETE ON public.external_shipment_events
FOR EACH ROW EXECUTE FUNCTION public.protect_external_lifecycle();
ALTER TABLE public.operation_notifications ALTER COLUMN audit_id DROP NOT NULL;
ALTER TABLE public.operation_notifications ADD COLUMN IF NOT EXISTS external_event_id integer;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.operation_notifications'::regclass AND conname='fk_operation_external_event') THEN
  ALTER TABLE public.operation_notifications ADD CONSTRAINT fk_operation_external_event FOREIGN KEY(external_event_id) REFERENCES public.external_shipment_events(id);
 END IF;
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.operation_notifications'::regclass AND conname='ck_operation_one_source') THEN
  ALTER TABLE public.operation_notifications ADD CONSTRAINT ck_operation_one_source CHECK((audit_id IS NOT NULL)<>(external_event_id IS NOT NULL));
 END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_operation_notification_external ON public.operation_notifications(external_event_id,recipient_id);
CREATE OR REPLACE FUNCTION public.protect_operation_notification() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE label text; expected_recipient integer; pid integer;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Notification history cannot be deleted'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.read_at IS NOT NULL THEN RAISE EXCEPTION 'New notifications must be unread'; END IF;
  NEW.created_at:=clock_timestamp() AT TIME ZONE 'UTC';
  IF NEW.audit_id IS NOT NULL THEN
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
  IF ROW(NEW.id,NEW.audit_id,NEW.external_event_id,NEW.recipient_id,NEW.title,NEW.body,NEW.created_at)
    IS DISTINCT FROM ROW(OLD.id,OLD.audit_id,OLD.external_event_id,OLD.recipient_id,OLD.title,OLD.body,OLD.created_at)
     OR OLD.read_at IS NOT NULL OR NEW.read_at IS NULL
  THEN RAISE EXCEPTION 'Only the first read timestamp may be recorded'; END IF;
 END IF;
 RETURN NEW;
END $$;
-- Original external allocations are the checkout authority; only a real pre-handoff cancellation releases them.
CREATE OR REPLACE FUNCTION public.protect_external_order_item_history() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF EXISTS(SELECT 1 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id
      WHERE s.order_id=NEW.order_id AND s.shop_id=NEW.shop_id)
  THEN RAISE EXCEPTION 'External OrderItem history is immutable after checkout'; END IF;
  RETURN NEW;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id
     WHERE s.order_id=OLD.order_id AND s.shop_id=OLD.shop_id) THEN
  IF TG_OP='DELETE' THEN RETURN OLD; END IF;
  IF EXISTS(SELECT 1 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id
      WHERE s.order_id=NEW.order_id AND s.shop_id=NEW.shop_id)
  THEN RAISE EXCEPTION 'External OrderItem history is immutable after checkout'; END IF;
  RETURN NEW;
 END IF;
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'External OrderItem history is immutable after checkout'; END IF;
 IF to_jsonb(NEW)-'inventory_reservation' IS DISTINCT FROM to_jsonb(OLD)-'inventory_reservation'
 THEN RAISE EXCEPTION 'External OrderItem history is immutable after checkout'; END IF;
 IF NEW.inventory_reservation::jsonb IS NOT DISTINCT FROM OLD.inventory_reservation::jsonb THEN RETURN NEW; END IF;
 IF (NEW.inventory_reservation::jsonb-'released') IS DISTINCT FROM (OLD.inventory_reservation::jsonb-'released')
     OR NEW.inventory_reservation::jsonb->'released' IS DISTINCT FROM 'true'::jsonb
     OR OLD.inventory_reservation::jsonb->'released' IS NOT DISTINCT FROM 'true'::jsonb
 THEN RAISE EXCEPTION 'External checkout reservation is immutable except verified cancellation release'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_external_order_item_history ON public.order_items;
CREATE TRIGGER protect_external_order_item_history BEFORE INSERT OR UPDATE OR DELETE ON public.order_items
FOR EACH ROW EXECUTE FUNCTION public.protect_external_order_item_history();
CREATE OR REPLACE FUNCTION public.require_external_release_completion() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE pid integer; fee integer; subtotal numeric; payment_status text;
BEGIN
 SELECT s.id,x.freight_vnd,s.subtotal,o.payment_status INTO pid,fee,subtotal,payment_status
 FROM public.external_shipments x JOIN public.seller_orders s ON s.id=x.parcel_id JOIN public.orders o ON o.id=s.order_id
 WHERE s.order_id=NEW.order_id AND s.shop_id=NEW.shop_id;
 IF pid IS NULL THEN RETURN NULL; END IF;
 IF EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND action='HANDOFF')
     OR NOT EXISTS(SELECT FROM public.seller_orders WHERE id=pid AND status='CANCELLED')
 THEN RAISE EXCEPTION 'External reservation release requires cancelled parcel before handoff'; END IF;
 IF (payment_status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED') OR EXISTS(
       SELECT FROM public.payments WHERE order_id=NEW.order_id AND status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')) OR EXISTS(
       SELECT FROM public.external_payment_attempts a JOIN public.external_payment_receipts r ON r.attempt_id=a.id
       WHERE a.order_id=NEW.order_id AND r.disposition='APPLIED')) AND NOT EXISTS(
     SELECT FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status='APPLIED'
       AND details->>'cancel_unfulfilled'='true' AND (details->>'goods')::numeric=subtotal
       AND (details->>'freight')::numeric=fee AND details->>'channel'='PAYOS'
       AND details->>'funded_by'='PLATFORM' AND movement_ref IS NOT NULL)
 THEN RAISE EXCEPTION 'Paid external cancellation requires full original-payment refund evidence'; END IF;
 RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS require_external_release_completion ON public.order_items;
CREATE CONSTRAINT TRIGGER require_external_release_completion AFTER UPDATE ON public.order_items
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.inventory_reservation->>'released'='true')
EXECUTE FUNCTION public.require_external_release_completion();
REVOKE ALL ON FUNCTION public.protect_external_order_item_history(),public.require_external_release_completion() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_order_item_history(),public.require_external_release_completion() TO flower_commercial_api;
-- Read-only proof predicate also protects RECEIVE of an older, unproven handoff.
CREATE OR REPLACE FUNCTION public.external_stock_issue_complete(pid integer,hid integer) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public AS $$
DECLARE line record; lot json; seen integer:=0; line_count integer:=0; total numeric; qty integer; source text; lots json; n integer;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM public.external_shipment_events WHERE id=hid AND parcel_id=pid AND action='HANDOFF') THEN RETURN false; END IF;
 FOR line IN SELECT i.* FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id AND s.seller_id=i.seller_id WHERE s.id=pid LOOP
  line_count:=line_count+1;
  source:=line.inventory_reservation->>'source';
  IF source IS NULL OR source NOT IN ('BATCH','VARIANT','PRE_ORDER')
     OR coalesce((line.inventory_reservation->>'released')::boolean,false) THEN RETURN false; END IF;
  IF source<>'BATCH' THEN
   IF (line.inventory_reservation->>'stock_quantity')::numeric IS DISTINCT FROM (CASE WHEN source='PRE_ORDER' THEN 0 ELSE line.quantity END) THEN RETURN false; END IF;
   CONTINUE;
  END IF;
  IF to_regclass('public.inventory_issues') IS NULL OR to_regclass('public.inventory_lot_details') IS NULL
     OR to_regclass('public.inventory_pickup_confirmations') IS NULL
     OR NOT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.inventory_issues') AND attname='external_handoff_event_id' AND NOT attisdropped)
  THEN RETURN false; END IF;
  lots:=line.inventory_reservation->'lots';
  IF json_typeof(lots) IS DISTINCT FROM 'array' OR json_array_length(lots)=0
     OR (line.inventory_reservation->>'stock_quantity')::numeric IS DISTINCT FROM line.quantity THEN RETURN false; END IF;
  SELECT count(*),sum((value->>'quantity')::numeric) INTO n,total FROM json_array_elements(lots);
  IF total IS DISTINCT FROM line.quantity OR n<>(SELECT count(DISTINCT value->>'batch_id') FROM json_array_elements(lots)) THEN RETURN false; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.inventory_pickup_confirmations c JOIN public.external_shipment_events e ON e.parcel_id=c.parcel_id
       WHERE c.parcel_id=pid AND e.id=hid AND c.actor_id=e.actor_id AND c.evidence_ref='external-handoff:'||hid::text) THEN RETURN false; END IF;
  FOR lot IN SELECT value FROM json_array_elements(lots) LOOP
   IF json_typeof(lot->'quantity') IS DISTINCT FROM 'number' OR (lot->>'quantity') !~ '^[1-9][0-9]*$'
       OR json_typeof(lot->'batch_id') IS DISTINCT FROM 'number' OR (lot->>'batch_id') !~ '^[1-9][0-9]*$' THEN RETURN false; END IF;
   qty:=(lot->>'quantity')::integer;
   IF NOT EXISTS(SELECT 1 FROM public.inventory_issues x JOIN public.inventory_batches b ON b.id=x.batch_id
       LEFT JOIN public.inventory_lot_details d ON d.batch_id=b.id
       WHERE x.parcel_id=pid AND x.order_item_id=line.id AND x.batch_id=(lot->>'batch_id')::integer
         AND b.variant_id=line.variant_id AND x.external_handoff_event_id=hid AND x.pickup_event_id IS NULL
         AND x.quantity=qty AND (x.unit_cost IS NULL OR x.unit_cost IS NOT DISTINCT FROM d.unit_cost)
         AND (x.unit_cost IS NULL OR x.unit_cost>=0 AND x.unit_cost::text NOT IN ('NaN','Infinity','-Infinity')))
   THEN RETURN false; END IF;
   seen:=seen+1;
  END LOOP;
 END LOOP;
 IF line_count=0 THEN RETURN false; END IF;
 IF seen=0 THEN RETURN true; END IF;
 RETURN (SELECT count(*)=seen FROM public.inventory_issues WHERE parcel_id=pid);
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN RETURN false;
END $$;
CREATE OR REPLACE FUNCTION public.require_external_issue_completion() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE hid integer;
BEGIN
 IF NEW.action NOT IN ('HANDOFF','RECEIVE','RECEIVE_DISPUTED') THEN RETURN NULL; END IF;
 hid:=CASE WHEN NEW.action='HANDOFF' THEN NEW.id ELSE (NEW.receipt_json->>'handoff_event_id')::integer END;
 IF NOT public.external_stock_issue_complete(NEW.parcel_id,hid)
 THEN RAISE EXCEPTION 'External handoff requires complete immutable stock issue proof' USING ERRCODE='PST01'; END IF;
 RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS require_external_issue_completion ON public.external_shipment_events;
CREATE CONSTRAINT TRIGGER require_external_issue_completion AFTER INSERT ON public.external_shipment_events
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_external_issue_completion();
REVOKE ALL ON FUNCTION public.external_stock_issue_complete(integer,integer),public.require_external_issue_completion() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.external_stock_issue_complete(integer,integer),public.require_external_issue_completion() TO flower_commercial_api;
REVOKE ALL ON public.external_shipment_events FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.external_shipment_events TO flower_commercial_api;
GRANT USAGE,SELECT ON SEQUENCE public.external_shipment_events_id_seq TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_lifecycle() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_lifecycle() TO flower_commercial_api;
COMMIT;
