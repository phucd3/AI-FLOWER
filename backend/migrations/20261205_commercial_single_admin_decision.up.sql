BEGIN;
CREATE OR REPLACE FUNCTION public.protect_financial_case_history() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Financial case history is append-only';
    END IF;
    IF OLD.status <> 'PENDING' OR NEW.status NOT IN ('APPLIED', 'REJECTED')
       OR NEW.reviewed_by IS NULL OR (NEW.reviewed_by = OLD.submitted_by AND NOT (
           current_user = 'flower_commercial_api'
           AND EXISTS (SELECT FROM public.seller_finance_events e
                       JOIN public.users u ON u.id=e.actor_id
                       WHERE e.subject_type='RECONCILE' AND e.subject_id=OLD.id
                         AND e.action='SINGLE_ADMIN_REVIEW' AND e.reason_code=NEW.status
                         AND u.id=NEW.reviewed_by AND u.role='ADMIN' AND u.status='ACTIVE')
         ))
       OR NEW.reviewed_at IS NULL OR NEW.outcome IS NULL
       OR ROW(OLD.id, OLD.parcel_id, OLD.kind, OLD.request_key, OLD.submitted_by,
              OLD.reason_code, OLD.evidence_ref, OLD.details::jsonb, OLD.created_at)
          IS DISTINCT FROM
          ROW(NEW.id, NEW.parcel_id, NEW.kind, NEW.request_key, NEW.submitted_by,
              NEW.reason_code, NEW.evidence_ref, NEW.details::jsonb, NEW.created_at) THEN
        RAISE EXCEPTION 'Financial case history is append-only except for independent resolution';
    END IF;
    RETURN NEW;
END;
$$;
COMMIT;
