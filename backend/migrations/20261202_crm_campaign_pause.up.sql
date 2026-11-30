BEGIN;

ALTER TABLE public.crm_campaigns DROP CONSTRAINT crm_campaigns_check;
ALTER TABLE public.crm_campaigns ADD COLUMN paused_at timestamp;
ALTER TABLE public.crm_campaigns ADD CONSTRAINT ck_crm_campaign_approval CHECK (
    (status = 'DRAFT' AND approved_by IS NULL AND approved_at IS NULL)
    OR (status IN ('APPROVED', 'PAUSED') AND approved_by IS NOT NULL AND approved_at IS NOT NULL)
    OR (status = 'CANCELLED' AND ((approved_by IS NULL) = (approved_at IS NULL)))
);
ALTER TABLE public.crm_campaigns ADD CONSTRAINT ck_crm_campaign_pause CHECK (
    (status = 'PAUSED') = (paused_at IS NOT NULL)
);

COMMIT;
