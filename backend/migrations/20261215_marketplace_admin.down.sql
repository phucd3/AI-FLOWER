-- Destructive rollback is refused once an audit or notification exists.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059, 1515);
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM public.admin_operation_audits)
       OR EXISTS(SELECT 1 FROM public.operation_notifications)
    THEN RAISE EXCEPTION 'Preserve account audit and notification history; use an application rollback'; END IF;
END $$;
DROP TABLE public.operation_notifications;
DROP TABLE public.admin_operation_audits;
DROP FUNCTION public.protect_operation_notification();
DROP FUNCTION public.protect_admin_operation_audit();
COMMIT;
