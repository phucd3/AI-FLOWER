BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059, 1723);
DO $$ BEGIN
    IF EXISTS (
        SELECT FROM public.seller_finance_events e
          JOIN public.financial_cases c ON c.id = e.subject_id
          JOIN public.seller_orders s ON s.id = c.parcel_id
         WHERE e.subject_type = 'RECONCILE'
           AND e.action IN ('PROCESSING', 'UNKNOWN', 'FAILED_VERIFIED')
           AND s.fulfillment_method <> 'EXTERNAL'
    ) THEN
        RAISE EXCEPTION 'Cannot rollback local payOS refund execution trigger while events exist';
    END IF;
END $$;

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
COMMIT;
