BEGIN;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.admin_operation_audits WHERE action='CAPACITY_UPDATE') THEN
 RAISE EXCEPTION 'Calendar revision history exists; keep additive schema for application rollback';
 END IF;
END $$;
ALTER TABLE public.admin_operation_audits DROP CONSTRAINT ck_admin_operation_action;
ALTER TABLE public.admin_operation_audits ADD CONSTRAINT ck_admin_operation_action CHECK(action IN ('LOCK','UNLOCK','DISABLE','UPDATE_PROFILE','NOTIFY','LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE'));
-- Keep harmless uniqueness/capacity invariants on rollback; do not remove history safeguards.
COMMIT;
