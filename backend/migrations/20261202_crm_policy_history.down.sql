BEGIN;

-- Fail atomically if the old constraint would discard approval history.
ALTER TABLE public.crm_policy_versions ADD CONSTRAINT crm_policy_versions_check CHECK (
    (status = 'APPROVED') = (approved_by IS NOT NULL AND approved_at IS NOT NULL)
);
ALTER TABLE public.crm_policy_versions DROP CONSTRAINT ck_crm_policy_approval;
DROP INDEX public.uq_crm_policy_one_active;

COMMIT;
