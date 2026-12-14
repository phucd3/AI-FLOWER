BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.seller_orders WHERE operations_policy IS NOT NULL) THEN
 RAISE EXCEPTION 'Merchant SLA history exists; keep the additive schema for application rollback';
 END IF;
END $$;
ALTER TABLE public.seller_orders DROP CONSTRAINT IF EXISTS ck_merchant_sla_snapshot;
ALTER TABLE public.seller_orders DROP COLUMN IF EXISTS operations_policy, DROP COLUMN IF EXISTS operations_activated_at, DROP COLUMN IF EXISTS confirmation_due_at, DROP COLUMN IF EXISTS seller_confirmed_at, DROP COLUMN IF EXISTS preparation_due_at, DROP COLUMN IF EXISTS prepared_at, DROP COLUMN IF EXISTS seller_confirmed_by, DROP COLUMN IF EXISTS prepared_by;
COMMIT;
