-- New parcels enroll explicitly. No historical deadline backfill.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1516);
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS operations_policy varchar(40);
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS operations_activated_at timestamp;
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS confirmation_due_at timestamp;
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS seller_confirmed_at timestamp;
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS preparation_due_at timestamp;
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS prepared_at timestamp;
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS seller_confirmed_by integer REFERENCES public.users(id);
ALTER TABLE public.seller_orders ADD COLUMN IF NOT EXISTS prepared_by integer REFERENCES public.users(id);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.seller_orders'::regclass AND conname='ck_merchant_sla_snapshot') THEN
 ALTER TABLE public.seller_orders ADD CONSTRAINT ck_merchant_sla_snapshot CHECK(
   ((seller_confirmed_at IS NULL)=(seller_confirmed_by IS NULL)) AND ((prepared_at IS NULL)=(prepared_by IS NULL)) AND (
   (operations_policy IS NULL AND operations_activated_at IS NULL AND confirmation_due_at IS NULL AND seller_confirmed_at IS NULL AND preparation_due_at IS NULL AND prepared_at IS NULL)
   OR (operations_policy='MERCHANT_60_60_V1' AND
       ((operations_activated_at IS NULL AND confirmation_due_at IS NULL AND seller_confirmed_at IS NULL AND preparation_due_at IS NULL AND prepared_at IS NULL)
        OR (operations_activated_at IS NOT NULL AND confirmation_due_at=operations_activated_at+interval '60 minutes' AND confirmation_due_at IS NOT NULL
            AND (seller_confirmed_at IS NULL OR seller_confirmed_at>=operations_activated_at)
            AND (prepared_at IS NULL OR (seller_confirmed_at IS NOT NULL AND prepared_at>=seller_confirmed_at)))))));
 END IF;
END $$;
COMMIT;
