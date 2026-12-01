BEGIN;
LOCK TABLE public.crm_loyalty_ledger IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.crm_loyalty_ledger WHERE parcel_id IS NOT NULL
               OR entry_type IN ('RESTORE','REINSTATE','OFFSET_BACK')) THEN
        RAISE EXCEPTION 'Cannot remove Commercial loyalty refund history';
    END IF;
END;
$$;
ALTER TABLE public.crm_loyalty_ledger
    DROP CONSTRAINT ck_crm_loyalty_event_delta,
    DROP CONSTRAINT ck_crm_loyalty_event_type,
    DROP COLUMN parcel_id,
    ADD CONSTRAINT ck_crm_loyalty_event_type CHECK (entry_type IN
        ('EARN','HOLD','REDEEM','RELEASE','EXPIRE','REVERSAL','DEBT_OFFSET','ADJUSTMENT')),
    ADD CONSTRAINT ck_crm_loyalty_event_delta CHECK (
        (points_quantity IS NULL AND points_delta <> 0)
        OR (points_quantity IS NOT NULL AND policy_id IS NOT NULL AND order_id IS NOT NULL AND (
            (entry_type = 'EARN' AND lot_id IS NULL AND expires_at IS NOT NULL AND points_delta = points_quantity)
            OR (lot_id IS NOT NULL AND (
                (entry_type IN ('HOLD','DEBT_OFFSET') AND points_delta = -points_quantity)
                OR (entry_type IN ('REDEEM','RELEASE','REVERSAL') AND points_delta = 0)
            ))
        ))
    );
COMMIT;
