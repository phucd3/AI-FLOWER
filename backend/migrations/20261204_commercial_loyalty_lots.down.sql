BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT FROM public.crm_loyalty_ledger WHERE points_quantity IS NOT NULL)
       OR EXISTS (SELECT FROM public.crm_loyalty_order_policy) THEN
        RAISE EXCEPTION 'Cannot remove Commercial loyalty ledger history';
    END IF;
END;
$$;
DROP TABLE public.crm_loyalty_order_policy;
ALTER TABLE public.crm_loyalty_ledger
    DROP CONSTRAINT ck_crm_loyalty_event_delta,
    DROP CONSTRAINT ck_crm_loyalty_event_type,
    DROP COLUMN policy_id,
    DROP COLUMN lot_id,
    DROP COLUMN points_quantity,
    ALTER COLUMN points_delta TYPE integer,
    ALTER COLUMN points_balance_after TYPE integer,
    ADD CONSTRAINT crm_loyalty_ledger_entry_type_check CHECK (entry_type IN
        ('EARN','REDEEM','EXPIRE','REVERSAL','ADJUSTMENT')),
    ADD CONSTRAINT crm_loyalty_ledger_points_delta_check CHECK (points_delta <> 0);

COMMIT;
