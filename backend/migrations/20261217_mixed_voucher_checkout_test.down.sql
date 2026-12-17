BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1718);
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Mixed voucher checkout rollback requires a TEST database';
    END IF;
    LOCK TABLE public.mixed_voucher_plans, public.mixed_voucher_groups,
        public.mixed_voucher_orders, public.mixed_voucher_cancellations, public.mixed_voucher_closed_requests IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.mixed_voucher_plans) OR EXISTS (SELECT FROM public.mixed_voucher_closed_requests) THEN
        RAISE EXCEPTION 'Preserve mixed voucher history and use a compatible rollback build';
    END IF;
END $$;
DROP TABLE public.mixed_voucher_cancellations, public.mixed_voucher_orders,
    public.mixed_voucher_groups, public.mixed_voucher_plans, public.mixed_voucher_closed_requests;
DROP FUNCTION public.protect_mixed_voucher_history(), public.verify_mixed_voucher_totals(),
    public.verify_mixed_voucher_order(), public.verify_mixed_voucher_cancellation(), public.lock_mixed_voucher_lifecycle();
COMMIT;
