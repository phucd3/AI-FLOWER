BEGIN;
DO $$ BEGIN
    IF EXISTS (SELECT FROM inventory_movements) OR EXISTS (SELECT FROM inventory_lot_details)
       OR EXISTS (SELECT FROM inventory_suppliers) OR EXISTS (SELECT FROM inventory_period_expenses) THEN
        RAISE EXCEPTION 'Inventory has history. Revert application and retain all extension tables';
    END IF;
END $$;
DROP TABLE inventory_period_expenses, inventory_movements, inventory_lot_details, inventory_suppliers;
COMMIT;
