-- Additive Commercial TEST finance boundary. No activation, provider or payout configuration.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1516);
-- Supporting evidence for an existing FinancialCase, never another money ledger.
CREATE TABLE IF NOT EXISTS public.external_refund_verifications(
 case_id varchar(32) PRIMARY KEY REFERENCES public.financial_cases(id),
 payment_id integer NOT NULL REFERENCES public.payments(id),
 amount_vnd bigint NOT NULL CHECK(amount_vnd>0),
 movement_ref varchar(100) NOT NULL UNIQUE CHECK(movement_ref=lower(movement_ref) AND movement_ref ~ '^[a-z][a-z0-9._:-]{5,99}$'),
 proof_sha256 char(64) NOT NULL CHECK(proof_sha256 ~ '^[0-9a-f]{64}$'),
 case_details jsonb NOT NULL,
 verification_kind text NOT NULL DEFAULT 'MANUALLY_VERIFIED_TEST' CHECK(verification_kind='MANUALLY_VERIFIED_TEST'),
 verified_by integer NOT NULL REFERENCES public.users(id),
 recorded_at timestamp NOT NULL DEFAULT timezone('UTC',clock_timestamp())
);
CREATE OR REPLACE FUNCTION public.protect_external_refund_verification() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Verified refund evidence is append-only'; END IF;
 PERFORM 1 FROM public.orders o JOIN public.seller_orders s ON s.order_id=o.id JOIN public.financial_cases c ON c.parcel_id=s.id WHERE c.id=NEW.case_id FOR UPDATE OF o;
 IF current_setting('transaction_isolation')<>'read committed' OR NOT EXISTS(
   SELECT FROM public.financial_cases c JOIN public.seller_orders s ON s.id=c.parcel_id
   JOIN public.commercial_order_origin origin ON origin.order_id=s.order_id JOIN public.payments p ON p.order_id=s.order_id
   JOIN public.seller_finance_events approved ON approved.subject_type='RECONCILE' AND approved.subject_id=c.id AND approved.action='APPROVED'
   JOIN public.users u ON u.id=NEW.verified_by
   WHERE c.id=NEW.case_id AND NOT EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=c.id AND action='FAILED_VERIFIED') AND c.kind='REFUND' AND c.status='PENDING' AND c.details::jsonb=NEW.case_details
    AND s.fulfillment_method='EXTERNAL' AND origin.data_mode='TEST' AND origin.source='TEST'
    AND p.id=NEW.payment_id AND p.method='PAYOS' AND p.status IN ('PAID','PARTIALLY_REFUNDED')
    AND NEW.amount_vnd=(c.details->>'goods')::numeric+(c.details->>'freight')::numeric
    AND c.details->>'channel'='PAYOS' AND c.details->>'funded_by'='PLATFORM'
    AND lower(p.transaction_code)<>NEW.movement_ref AND u.role='ADMIN' AND u.status='ACTIVE' AND approved.actor_id=u.id
    AND (SELECT count(*) FROM public.users WHERE role='ADMIN')=1)
 THEN RAISE EXCEPTION 'Verification must bind original TEST capture, approved case, amount and actor'; END IF;
 IF EXISTS(SELECT FROM public.financial_cases WHERE id<>NEW.case_id AND lower(movement_ref)=NEW.movement_ref)
    OR EXISTS(SELECT FROM public.seller_withdrawals WHERE lower(payout_reference)=NEW.movement_ref)
 THEN RAISE EXCEPTION 'Refund transfer reference already consumed'; END IF;
 NEW.recorded_at:=timezone('UTC',clock_timestamp());RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS external_refund_verification_guard ON public.external_refund_verifications;
CREATE TRIGGER external_refund_verification_guard BEFORE INSERT OR UPDATE OR DELETE ON public.external_refund_verifications FOR EACH ROW EXECUTE FUNCTION public.protect_external_refund_verification();
DROP TRIGGER IF EXISTS external_refund_verification_truncate ON public.external_refund_verifications;
CREATE TRIGGER external_refund_verification_truncate BEFORE TRUNCATE ON public.external_refund_verifications FOR EACH STATEMENT EXECUTE FUNCTION public.protect_external_refund_verification();
REVOKE ALL ON public.external_refund_verifications FROM PUBLIC,flower_commercial_api;
GRANT SELECT,INSERT ON public.external_refund_verifications TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_external_refund_verification() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_refund_verification() TO flower_commercial_api;

-- Independent invariant checker for persisted unit plans. The application still
-- calls the previously qualified Python calculator, not this SQL as a replacement.
CREATE OR REPLACE FUNCTION public.check_external_refund_units(pid integer,cid varchar,details jsonb) RETURNS boolean
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog AS $$
DECLARE source jsonb; line jsonb; requested jsonb; row jsonb; actual record; parcel public.seller_orders;
 policy jsonb; taxed boolean; original_commission numeric; taxable numeric; weight numeric:=0; previous_comm numeric:=0; cash_comm numeric; voucher_comm numeric; point_comm numeric;
 oldq numeric; newq numeric; countq numeric; oldcash numeric; newcash numeric; oldvoucher numeric; newvoucher numeric; oldpoints numeric; newpoints numeric;
 pricing_only boolean:=coalesce(details->>'check_pricing_only'='true',false);
 oldseller numeric; newseller numeric; cc numeric; fc numeric; dc numeric; dv numeric; dp numeric; ds numeric; budget boolean; expected jsonb:='[]';
BEGIN
 SELECT * INTO parcel FROM public.seller_orders WHERE id=pid;
 PERFORM 1 FROM public.orders WHERE id=parcel.order_id FOR UPDATE;
 IF current_setting('transaction_isolation')<>'read committed' THEN RETURN false; END IF;
 SELECT snapshot::jsonb->'refund_pricing' INTO source FROM public.external_shipments WHERE parcel_id=pid;
 IF NOT pricing_only AND jsonb_array_length(coalesce(details->'refund_lines','[]'))=0 THEN RETURN details->'unit_allocation'='[]'::jsonb AND (details->>'goods')::numeric=0 AND (details->>'seller_share')::numeric=0; END IF;
 IF jsonb_typeof(source->'version') IS DISTINCT FROM 'number' OR jsonb_typeof(source->'commission_vnd') IS DISTINCT FROM 'number' OR source->>'version' IS DISTINCT FROM '1' OR jsonb_typeof(source->'lines') IS DISTINCT FROM 'array'
   OR (source->>'commission_vnd')::numeric IS DISTINCT FROM parcel.commission_amount THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM public.financial_cases WHERE parcel_id=pid AND id<>cid AND kind='REFUND' AND status='PENDING') THEN RETURN false; END IF;
 IF (SELECT count(*) FROM jsonb_array_elements(source->'lines'))<>(SELECT count(DISTINCT value->>'item_id') FROM jsonb_array_elements(source->'lines'))
   OR (SELECT count(*) FROM jsonb_array_elements(source->'lines'))<>(SELECT count(*) FROM public.order_items WHERE order_id=parcel.order_id AND shop_id=parcel.shop_id)
   OR (SELECT count(*) FROM jsonb_array_elements(details->'refund_lines'))<>(SELECT count(DISTINCT value->>'item_id') FROM jsonb_array_elements(details->'refund_lines')) THEN RETURN false; END IF;
 SELECT f.terms INTO policy FROM public.commercial_voucher_item_funding f JOIN public.order_items i ON i.id=f.order_item_id WHERE i.order_id=parcel.order_id LIMIT 1;
 IF (SELECT count(DISTINCT f.terms) FROM public.commercial_voucher_item_funding f JOIN public.order_items i ON i.id=f.order_item_id WHERE i.order_id=parcel.order_id)>1 THEN RETURN false; END IF;
 IF (SELECT sum((v->>'cash_vnd')::numeric) FROM jsonb_array_elements(source->'lines') v) IS DISTINCT FROM parcel.subtotal
   OR (SELECT sum((v->>'taxable_voucher_vnd')::numeric) FROM jsonb_array_elements(source->'lines') v) IS DISTINCT FROM coalesce((SELECT taxable_voucher FROM public.commercial_parcel_subsidy_commission WHERE parcel_id=pid),0)
   OR (SELECT sum((v->>'taxable_loyalty_vnd')::numeric) FROM jsonb_array_elements(source->'lines') v) IS DISTINCT FROM coalesce((SELECT taxable_points FROM public.commercial_parcel_subsidy_commission WHERE parcel_id=pid),0) THEN RETURN false; END IF;
 original_commission:=parcel.commission_amount;
 SELECT sum((value->>'cash_vnd')::numeric+(value->>'taxable_voucher_vnd')::numeric+(value->>'taxable_loyalty_vnd')::numeric) INTO taxable FROM jsonb_array_elements(source->'lines');
 IF taxable<original_commission THEN RETURN false; END IF;
 FOR line IN SELECT value FROM jsonb_array_elements(source->'lines') ORDER BY (value->>'item_id')::integer LOOP
   IF jsonb_typeof(line) IS DISTINCT FROM 'object' OR NOT (line ?& ARRAY['item_id','quantity','cash_vnd','seller_discount_vnd','platform_voucher_vnd','loyalty_vnd','taxable_voucher_vnd','taxable_loyalty_vnd','refund_budget']) OR (SELECT count(*) FROM jsonb_object_keys(line))<>9
     OR EXISTS(SELECT FROM jsonb_each(line) f WHERE f.key<>'refund_budget' AND (jsonb_typeof(f.value) IS DISTINCT FROM 'number' OR f.value::text !~ '^[0-9]+$'))
     OR line->>'refund_budget' NOT IN ('RETAIN','PRORATE_VERIFIED_LINES') THEN RETURN false; END IF;
   SELECT i.*,coalesce(v.seller_vnd,0) sd,coalesce(v.platform_vnd,0) vp,coalesce(l.discount_vnd,0) lp INTO actual FROM public.order_items i
    LEFT JOIN public.commercial_voucher_item_funding v ON v.order_item_id=i.id LEFT JOIN public.commercial_loyalty_item_discount l ON l.order_item_id=i.id
    WHERE i.id=(line->>'item_id')::integer AND i.order_id=parcel.order_id AND i.shop_id=parcel.shop_id;
   IF actual.id IS NULL OR actual.quantity IS DISTINCT FROM (line->>'quantity')::numeric OR actual.line_total IS DISTINCT FROM (line->>'cash_vnd')::numeric
     OR actual.sd IS DISTINCT FROM (line->>'seller_discount_vnd')::numeric OR actual.vp IS DISTINCT FROM (line->>'platform_voucher_vnd')::numeric OR actual.lp IS DISTINCT FROM (line->>'loyalty_vnd')::numeric
     OR (line->>'taxable_voucher_vnd')::numeric NOT BETWEEN 0 AND actual.vp OR (line->>'taxable_loyalty_vnd')::numeric NOT BETWEEN 0 AND actual.lp THEN RETURN false; END IF;
   taxed:=coalesce(policy->>'commission_basis'='SELLER_GOODS_BEFORE_COMMISSION' AND (policy->>'scope'='PLATFORM' OR policy->>'scope'='SHOP' AND (policy->>'shop_id')::integer=actual.shop_id)
     AND (coalesce(policy->'product_ids','[]')='[]'::jsonb AND coalesce(policy->'variant_ids','[]')='[]'::jsonb OR policy->'product_ids' @> jsonb_build_array(actual.product_id) OR policy->'variant_ids' @> jsonb_build_array(actual.variant_id)),false);
   IF (line->>'taxable_voucher_vnd')::numeric IS DISTINCT FROM (CASE WHEN taxed THEN actual.vp ELSE 0 END) OR (line->>'taxable_loyalty_vnd')::numeric IS DISTINCT FROM (CASE WHEN taxed THEN actual.lp ELSE 0 END)
      OR line->>'refund_budget' IS DISTINCT FROM coalesce(policy->>'refund_budget','RETAIN') THEN RETURN false; END IF;
   weight:=weight+actual.line_total;
   cash_comm:=CASE WHEN taxable>0 THEN floor(original_commission*weight/taxable+0.5) ELSE 0 END-previous_comm;previous_comm:=previous_comm+cash_comm;
   weight:=weight+(line->>'taxable_voucher_vnd')::numeric;
   voucher_comm:=CASE WHEN taxable>0 THEN floor(original_commission*weight/taxable+0.5) ELSE 0 END-previous_comm;previous_comm:=previous_comm+voucher_comm;
   weight:=weight+(line->>'taxable_loyalty_vnd')::numeric;
   point_comm:=CASE WHEN taxable>0 THEN floor(original_commission*weight/taxable+0.5) ELSE 0 END-previous_comm;previous_comm:=previous_comm+point_comm;
   SELECT value INTO requested FROM jsonb_array_elements(details->'refund_lines') WHERE value->>'item_id'=line->>'item_id';
   IF requested IS NULL THEN CONTINUE; END IF;
   IF requested->>'quantity' !~ '^[1-9][0-9]*$' THEN RETURN false; END IF;
   SELECT coalesce(sum((v->>'quantity')::numeric),0) INTO oldq FROM public.financial_cases c CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.details::jsonb->'unit_allocation','[]')) v
     WHERE c.parcel_id=pid AND c.id<>cid AND c.kind='REFUND' AND c.status='APPLIED' AND v->>'item_id'=line->>'item_id';
   countq:=(requested->>'quantity')::numeric;newq:=oldq+countq;
   IF newq>actual.quantity THEN RETURN false; END IF;
   oldcash:=floor(actual.line_total*oldq/actual.quantity+0.5);newcash:=floor(actual.line_total*newq/actual.quantity+0.5);
   oldvoucher:=floor(actual.vp*oldq/actual.quantity+0.5);newvoucher:=floor(actual.vp*newq/actual.quantity+0.5);
   oldpoints:=floor(actual.lp*oldq/actual.quantity+0.5);newpoints:=floor(actual.lp*newq/actual.quantity+0.5);
   oldseller:=floor(actual.sd*oldq/actual.quantity+0.5);newseller:=floor(actual.sd*newq/actual.quantity+0.5);
   dc:=newcash-oldcash;dv:=newvoucher-oldvoucher;dp:=newpoints-oldpoints;ds:=newseller-oldseller;
   cc:=CASE WHEN actual.line_total>0 THEN floor(cash_comm*newcash/actual.line_total+0.5)-floor(cash_comm*oldcash/actual.line_total+0.5) ELSE 0 END;
   fc:=CASE WHEN actual.vp>0 THEN floor(voucher_comm*newvoucher/actual.vp+0.5)-floor(voucher_comm*oldvoucher/actual.vp+0.5) ELSE 0 END
     +CASE WHEN actual.lp>0 THEN floor(point_comm*newpoints/actual.lp+0.5)-floor(point_comm*oldpoints/actual.lp+0.5) ELSE 0 END;
   IF (requested->>'goods_vnd')::numeric<>dc THEN RETURN false; END IF;
   budget:=line->>'refund_budget'='PRORATE_VERIFIED_LINES';
   row:=jsonb_build_object('item_id',actual.id,'quantity',countq,'cash_vnd',dc,'seller_discount_vnd',ds,'platform_voucher_vnd',dv,'loyalty_vnd',dp,'cash_commission_vnd',cc,'funding_commission_vnd',fc,'commission_vnd',cc+fc,'seller_recovery_vnd',dc+dv+dp-cc-fc,'budget_seller_vnd',CASE WHEN budget THEN ds ELSE 0 END,'budget_platform_vnd',CASE WHEN budget THEN dv ELSE 0 END);
   expected:=expected||jsonb_build_array(row);
 END LOOP;
 IF pricing_only THEN RETURN true; END IF;
 RETURN expected=details->'unit_allocation' AND jsonb_array_length(expected)=jsonb_array_length(details->'refund_lines')
   AND (SELECT coalesce(sum((value->>'cash_vnd')::numeric),0) FROM jsonb_array_elements(expected))=(details->>'goods')::numeric
   AND (SELECT coalesce(sum((value->>'cash_vnd')::numeric-(value->>'cash_commission_vnd')::numeric),0) FROM jsonb_array_elements(expected))=(details->>'seller_share')::numeric;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR division_by_zero THEN RETURN false;
END $$;
REVOKE ALL ON FUNCTION public.check_external_refund_units(integer,varchar,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.check_external_refund_units(integer,varchar,jsonb) TO flower_commercial_api;

CREATE OR REPLACE FUNCTION public.guard_external_refund_pricing() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF public.check_external_refund_units(NEW.parcel_id,'',jsonb_build_object('check_pricing_only',true)) IS NOT TRUE
 THEN RAISE EXCEPTION 'External refund pricing disagrees with immutable checkout facts'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.guard_external_refund_pricing() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.guard_external_refund_pricing() TO flower_commercial_api;
DROP TRIGGER IF EXISTS external_refund_pricing_proof ON public.external_shipments;
CREATE CONSTRAINT TRIGGER external_refund_pricing_proof AFTER INSERT ON public.external_shipments
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_external_refund_pricing();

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
   IF json_typeof(NEW.details) IS DISTINCT FROM 'object' OR EXISTS(SELECT FROM jsonb_object_keys(NEW.details::jsonb) k WHERE NOT k=ANY(ARRAY['goods','freight','seller_share','seller_freight_share','channel','funded_by','cancel_unfulfilled','external_resolution_id','refund_lines','unit_allocation'])) THEN RAISE EXCEPTION 'Unexpected carrier refund intent field'; END IF;
   IF NEW.details->>'channel' IS DISTINCT FROM 'PAYOS' OR NEW.details->>'funded_by' IS DISTINCT FROM 'PLATFORM'
      OR coalesce(NEW.details->>'goods','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'freight','') !~ '^[0-9]+([.]0+)?$'
      OR coalesce(NEW.details->>'seller_share','') !~ '^[0-9]+([.]0+)?$' OR coalesce(NEW.details->>'seller_freight_share','') !~ '^[0-9]+([.]0+)?$'
   THEN RAISE EXCEPTION 'Carrier refund requires whole VND original-channel allocation'; END IF;
   a:=(NEW.details->>'goods')::numeric;b:=(NEW.details->>'freight')::numeric;
   SELECT coalesce(sum((details->>'goods')::numeric),0),coalesce(sum((details->>'freight')::numeric),0)
   INTO other_goods,other_freight FROM public.financial_cases WHERE parcel_id=pid AND kind='REFUND' AND status IN ('PENDING','APPLIED') AND id<>NEW.id;
   IF (a+b<=0 AND jsonb_array_length(coalesce(NEW.details::jsonb->'unit_allocation','[]'))=0) OR a+other_goods>goods OR b+other_freight>fee THEN RAISE EXCEPTION 'Carrier refund exceeds collected parcel funds'; END IF;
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
    recovery:=(NEW.details->>'seller_share')::numeric+funding-reversed+(NEW.details->>'seller_freight_share')::numeric;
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
REVOKE ALL ON FUNCTION public.protect_external_finance() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_finance() TO flower_commercial_api;
DROP TRIGGER IF EXISTS protect_external_financial_case ON public.financial_cases;
CREATE TRIGGER protect_external_financial_case BEFORE INSERT OR UPDATE ON public.financial_cases FOR EACH ROW EXECUTE FUNCTION public.protect_external_finance();
DROP TRIGGER IF EXISTS protect_external_settlement ON public.seller_settlements;
CREATE TRIGGER protect_external_settlement BEFORE INSERT OR UPDATE OR DELETE ON public.seller_settlements FOR EACH ROW EXECUTE FUNCTION public.protect_external_finance();
CREATE OR REPLACE FUNCTION public.guard_external_refund_execution_event() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE parcel integer; oid integer;
BEGIN
 IF NEW.subject_type<>'RECONCILE' OR NEW.action NOT IN ('PROCESSING','UNKNOWN','FAILED_VERIFIED') THEN RETURN NEW; END IF;
 SELECT s.id,s.order_id INTO parcel,oid FROM public.financial_cases c JOIN public.seller_orders s ON s.id=c.parcel_id WHERE c.id=NEW.subject_id AND s.fulfillment_method='EXTERNAL';
 IF parcel IS NULL THEN RAISE EXCEPTION 'Execution states are qualified only for external TEST refunds'; END IF;
 PERFORM 1 FROM public.orders WHERE id=oid FOR UPDATE;
 IF NOT EXISTS(SELECT FROM public.financial_cases c JOIN public.users u ON u.id=NEW.actor_id JOIN public.commercial_order_origin o ON o.order_id=oid WHERE c.id=NEW.subject_id AND c.status='PENDING' AND c.kind='REFUND' AND (c.details->>'goods')::numeric+(c.details->>'freight')::numeric>0 AND u.role='ADMIN' AND u.status='ACTIVE' AND o.data_mode='TEST' AND o.source='TEST')
 OR NOT EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.subject_id AND action='APPROVED' AND actor_id=NEW.actor_id)
 OR (SELECT count(*) FROM public.users WHERE role='ADMIN')<>1
 THEN RAISE EXCEPTION 'Active Single Admin approval required for refund execution state'; END IF;
 IF NEW.action IN ('PROCESSING','UNKNOWN') AND EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.subject_id AND action IN ('UNKNOWN','FAILED_VERIFIED')) THEN RAISE EXCEPTION 'Never start another attempt for an uncertain case'; END IF;
 IF NEW.action IN ('UNKNOWN','FAILED_VERIFIED') AND NOT EXISTS(SELECT FROM public.seller_finance_events WHERE subject_type='RECONCILE' AND subject_id=NEW.subject_id AND action='PROCESSING') THEN RAISE EXCEPTION 'Processing evidence required before outcome'; END IF;
 IF NEW.action='FAILED_VERIFIED' AND (NEW.reason_code IS DISTINCT FROM 'NOT_EXECUTED' OR NOT EXISTS(SELECT FROM public.external_documents WHERE id=substring(NEW.evidence_ref FROM 14) AND parcel_id=parcel AND NEW.evidence_ref ~ '^external-doc:[0-9a-f]{32}$') OR EXISTS(SELECT FROM public.external_refund_verifications WHERE case_id=NEW.subject_id)) THEN RAISE EXCEPTION 'Unexecuted refund requires private failure evidence and no successful verification'; END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.guard_external_refund_execution_event() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.guard_external_refund_execution_event() TO flower_commercial_api;
DROP TRIGGER IF EXISTS external_refund_execution_guard ON public.seller_finance_events;
CREATE TRIGGER external_refund_execution_guard BEFORE INSERT ON public.seller_finance_events FOR EACH ROW EXECUTE FUNCTION public.guard_external_refund_execution_event();

-- Keep immutable history and DELETE/TRUNCATE unavailable to the runtime role.
REVOKE DELETE,TRUNCATE ON public.financial_cases,public.seller_settlements,public.seller_finance_events,public.seller_obligation_entries FROM flower_commercial_api;
REVOKE UPDATE ON public.seller_settlements,public.seller_finance_events,public.seller_obligation_entries FROM flower_commercial_api;
COMMIT;
