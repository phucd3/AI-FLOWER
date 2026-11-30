BEGIN;
CREATE TABLE inventory_pickup_confirmations (
    parcel_id integer PRIMARY KEY REFERENCES seller_orders(id),
    actor_id integer NOT NULL REFERENCES users(id),
    evidence_ref varchar(100) NOT NULL,
    allocation jsonb NOT NULL,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE TABLE inventory_issues (
    order_item_id integer NOT NULL REFERENCES order_items(id),
    batch_id integer NOT NULL REFERENCES inventory_batches(id),
    parcel_id integer NOT NULL REFERENCES inventory_pickup_confirmations(parcel_id),
    pickup_event_id integer NOT NULL REFERENCES delivery_events(id),
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_cost numeric(14,2),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    PRIMARY KEY(order_item_id, batch_id)
);
ALTER TABLE inventory_movements ADD COLUMN refund_case_id varchar(32) REFERENCES financial_cases(id);
ALTER TABLE inventory_movements ADD COLUMN incident_event_id integer REFERENCES delivery_events(id);
CREATE INDEX inventory_issues_parcel_idx ON inventory_issues(parcel_id);
CREATE INDEX inventory_movements_returns_time_idx ON inventory_movements(created_at)
    WHERE action IN ('RETURN','RETURN_WASTE');
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN
        GRANT SELECT, INSERT ON inventory_pickup_confirmations, inventory_issues TO flower_commercial_api;
    END IF;
END $$;
COMMIT;
