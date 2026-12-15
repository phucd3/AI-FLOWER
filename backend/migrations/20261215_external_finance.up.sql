-- Additive Commercial TEST finance boundary. No activation, provider or payout configuration.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1516);
CREATE OR REPLACE FUNCTION public.protect_external_finance() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE pid integer; oid integer; goods numeric; fee numeric; commission numeric; buyer integer; actor integer;
        seller_user integer; a numeric; b numeric; recovery numeric; other_goods numeric; other_freight numeric; entitlement numeric; funding numeric; reversed numeric;
        resolution public.external_claim_events; root public.external_claim_events; prior public.financial_cases;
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
  IF NEW.credit IS DISTINCT FROM NEW.seller_net+fee-recovery OR NEW.credit>0 AND NOT EXISTS(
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
   IF NEW.details->>'channel' IS DISTINCT FROM 'PAYOS' OR NEW.details->>'funded_by' IS DISTINCT FROM 'PLATFORM'
      OR coalesce(NEW.details->>'goods','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'freight','') !~ '^[0-9]+([.]0+)?$'
      OR coalesce(NEW.details->>'seller_share','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'seller_freight_share','') !~ '^[0-9]+([.]0+)?$'
   THEN RAISE EXCEPTION 'Carrier refund requires whole VND original-channel allocation'; END IF;
   a:=(NEW.details->>'goods')::numeric;b:=(NEW.details->>'freight')::numeric;
   SELECT coalesce(sum((details->>'goods')::numeric),0),coalesce(sum((details->>'freight')::numeric),0)
   INTO other_goods,other_freight FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id;
   IF a+b<=0 OR a+other_goods>goods OR b+other_freight>fee THEN RAISE EXCEPTION 'Carrier refund exceeds collected parcel funds'; END IF;
   IF NEW.details->>'cancel_unfulfilled'='true' THEN
    IF a<>goods OR b<>fee OR (NEW.details->>'seller_share')::numeric<>0 OR (NEW.details->>'seller_freight_share')::numeric<>0
      OR EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND action='HANDOFF')
      OR EXISTS(SELECT FROM public.seller_settlements WHERE seller_order_id=pid)
      OR EXISTS(SELECT FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id)
    THEN RAISE EXCEPTION 'Carrier pre-handoff cancellation requires full goods and freight refund'; END IF;
   ELSE
    -- Post-handoff goods recovery remains closed pending Owner's explicit policy.
    IF a<>0 OR (NEW.details->>'seller_share')::numeric<>0 OR (NEW.details->>'seller_freight_share')::numeric<>b
       OR NOT EXISTS(SELECT FROM public.external_shipment_events WHERE parcel_id=pid AND action='HANDOFF')
    THEN RAISE EXCEPTION 'Only evidence-bound carrier freight refunds are qualified'; END IF;
    SELECT * INTO resolution FROM public.external_claim_events WHERE id::text=NEW.details->>'external_resolution_id'
      AND parcel_id=pid AND action='RESOLVE' AND details->>'outcome'='REFUND_AUTHORIZED';
    IF resolution.id IS NULL OR b>(resolution.details->>'freight_vnd')::numeric THEN RAISE EXCEPTION 'Carrier refund resolution missing or exceeded'; END IF;
    SELECT coalesce(sum((details->>'freight')::numeric),0) INTO recovery FROM public.financial_cases
      WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id AND details->>'external_resolution_id'=resolution.id::text;
    IF b+recovery>(resolution.details->>'freight_vnd')::numeric THEN RAISE EXCEPTION 'Carrier refund authorization exceeded'; END IF;
   END IF;
   IF NEW.status='APPLIED' AND (NEW.reviewed_at IS NULL OR NEW.reviewed_by IS NULL
       OR NOT EXISTS(SELECT FROM public.seller_finance_events e JOIN public.users u ON u.id=e.actor_id WHERE e.subject_type='RECONCILE' AND e.subject_id=NEW.id AND e.action='APPROVED' AND e.actor_id=NEW.reviewed_by AND u.role='ADMIN' AND u.status='ACTIVE')
       OR NEW.movement_ref IS NULL OR NEW.outcome->>'refund_destination' IS DISTINCT FROM 'ORIGINAL'
       OR (NEW.outcome->>'amount')::numeric IS DISTINCT FROM a+b
       OR coalesce(NEW.outcome->>'proof_sha256','') !~ '^[0-9a-f]{64}$')
   THEN RAISE EXCEPTION 'Original-channel refund movement and private proof required'; END IF;
  END IF;
 END IF;
 IF NOT EXISTS(SELECT FROM public.users WHERE id=actor AND role='ADMIN' AND status='ACTIVE')
    OR (SELECT count(*) FROM public.users WHERE role='ADMIN')<>1 THEN RAISE EXCEPTION 'Active Single Admin financial actor required'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.protect_external_finance() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_finance() TO flower_commercial_api;
DROP TRIGGER IF EXISTS protect_external_financial_case ON public.financial_cases;
CREATE TRIGGER protect_external_financial_case BEFORE INSERT OR UPDATE ON public.financial_cases FOR EACH ROW EXECUTE FUNCTION public.protect_external_finance();
DROP TRIGGER IF EXISTS protect_external_settlement ON public.seller_settlements;
CREATE TRIGGER protect_external_settlement BEFORE INSERT OR UPDATE OR DELETE ON public.seller_settlements FOR EACH ROW EXECUTE FUNCTION public.protect_external_finance();
-- Keep immutable history and DELETE/TRUNCATE unavailable to the runtime role.
REVOKE DELETE,TRUNCATE ON public.financial_cases,public.seller_settlements,public.seller_finance_events,public.seller_obligation_entries FROM flower_commercial_api;
REVOKE UPDATE ON public.seller_settlements,public.seller_finance_events,public.seller_obligation_entries FROM flower_commercial_api;
COMMIT;
