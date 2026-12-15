-- Commercial TEST only. Carrier reports never create Driver/cash/settlement records.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
CREATE TABLE IF NOT EXISTS public.external_shipment_events (
 id serial PRIMARY KEY,
 parcel_id integer NOT NULL REFERENCES public.external_shipments(parcel_id),
 actor_id integer NOT NULL REFERENCES public.users(id),
 revision integer NOT NULL CHECK(revision>0),
 action varchar(24) NOT NULL CHECK(action IN ('CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED','RECEIVE','DISPUTE')),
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
 CONSTRAINT ck_external_event_receipt CHECK((action='RECEIVE')=(receipt_json IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_external_shipment_events_parcel_id ON public.external_shipment_events(parcel_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_external_tracking ON public.external_shipment_events(carrier,tracking_code) WHERE action='HANDOFF';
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
    AND ((NEW.action IN ('RECEIVE','DISPUTE') AND id=buyer AND role='CUSTOMER')
     OR (NEW.action NOT IN ('RECEIVE','DISPUTE') AND id=seller_user AND role='SELLER')))
 THEN RAISE EXCEPTION 'External event owner/role mismatch'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.payments p JOIN public.orders o ON o.id=p.order_id
    JOIN public.external_payment_attempts a ON a.order_id=o.id AND a.provider='PAYOS'
    JOIN public.external_payment_receipts r ON r.attempt_id=a.id AND r.provider=a.provider
    WHERE o.id=oid AND o.status<>'CANCELLED' AND o.payment_status='PAID' AND p.method='PAYOS' AND p.status='PAID'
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
  WHEN NEW.action='DISPUTE' AND current_state IN ('IN_TRANSIT','DELIVERY_REPORTED','DELIVERY_FAILED','RETURN_REPORTED','RECEIVED') THEN 'DISPUTED'
  ELSE NULL END;
 IF target IS NULL OR NEW.state IS DISTINCT FROM target THEN RAISE EXCEPTION 'External lifecycle transition invalid'; END IF;
 IF NEW.action='HANDOFF' AND (NEW.carrier IS DISTINCT FROM snapshot_carrier OR NEW.tracking_code IS NULL OR NEW.tracking_code !~ '^[A-Z0-9][A-Z0-9-]{4,59}$')
    OR NEW.action<>'HANDOFF' AND (NEW.carrier IS NOT NULL OR NEW.tracking_code IS NOT NULL)
 THEN RAISE EXCEPTION 'Carrier/tracking differs from checkout handoff contract'; END IF;
 IF NEW.action='RECEIVE' THEN
  SELECT id INTO handoff FROM public.external_shipment_events WHERE parcel_id=NEW.parcel_id AND action='HANDOFF';
  IF json_typeof(NEW.receipt_json->'handoff_event_id') IS DISTINCT FROM 'number'
      OR (NEW.receipt_json->>'handoff_event_id')::numeric IS DISTINCT FROM handoff
      OR json_typeof(NEW.receipt_json->'lines') IS DISTINCT FROM 'array'
  THEN RAISE EXCEPTION 'Exact external handoff receipt required'; END IF;
  IF EXISTS(SELECT 1 FROM json_array_elements(NEW.receipt_json->'lines') line
      WHERE json_typeof(line->'order_item_id') IS DISTINCT FROM 'number' OR json_typeof(line->'quantity') IS DISTINCT FROM 'number'
         OR (line->>'order_item_id') !~ '^[1-9][0-9]*$' OR (line->>'quantity') !~ '^[1-9][0-9]*$')
     OR (SELECT count(*) FROM json_array_elements(NEW.receipt_json->'lines'))<>
        (SELECT count(DISTINCT line->>'order_item_id') FROM json_array_elements(NEW.receipt_json->'lines') line)
     OR EXISTS(SELECT 1 FROM (
       (SELECT i.id::numeric,i.quantity::numeric FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=NEW.parcel_id
        EXCEPT SELECT (line->>'order_item_id')::numeric,(line->>'quantity')::numeric FROM json_array_elements(NEW.receipt_json->'lines') line)
       UNION ALL
       (SELECT (line->>'order_item_id')::numeric,(line->>'quantity')::numeric FROM json_array_elements(NEW.receipt_json->'lines') line
        EXCEPT SELECT i.id::numeric,i.quantity::numeric FROM public.order_items i JOIN public.seller_orders s ON s.order_id=i.order_id AND s.shop_id=i.shop_id WHERE s.id=NEW.parcel_id)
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
   SELECT e.parcel_id,CASE WHEN e.action IN ('RECEIVE','DISPUTE') THEN v.user_id ELSE o.customer_id END,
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
REVOKE ALL ON public.external_shipment_events FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.external_shipment_events TO flower_commercial_api;
GRANT USAGE,SELECT ON SEQUENCE public.external_shipment_events_id_seq TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_lifecycle() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_lifecycle() TO flower_commercial_api;
COMMIT;
