BEGIN;
LOCK TABLE cod_failed_advance_events IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM cod_failed_advance_events) THEN
        RAISE EXCEPTION 'Cannot remove COD reimbursement audit history';
    END IF;
END $$;
DROP TABLE cod_failed_advance_events;
COMMIT;
