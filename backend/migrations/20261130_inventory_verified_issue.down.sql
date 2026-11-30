BEGIN;
LOCK TABLE inventory_movements, inventory_pickup_confirmations, inventory_issues IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM inventory_pickup_confirmations)
       OR EXISTS (SELECT 1 FROM inventory_issues)
       OR EXISTS (SELECT 1 FROM inventory_movements WHERE refund_case_id IS NOT NULL OR incident_event_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Cannot remove inventory issue or linked return history';
    END IF;
END $$;
DROP INDEX inventory_movements_returns_time_idx;
ALTER TABLE inventory_movements DROP COLUMN refund_case_id, DROP COLUMN incident_event_id;
DROP TABLE inventory_issues, inventory_pickup_confirmations;
COMMIT;
