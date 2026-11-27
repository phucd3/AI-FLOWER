-- Approved Phase 8A.9 migration for PostgreSQL deployments.
-- Review and back up the target database before applying; do not apply to DEV/production without the relevant Owner approval.
BEGIN;
ALTER TABLE delivery_jobs DROP CONSTRAINT IF EXISTS ck_delivery_jobs_status;
ALTER TABLE delivery_jobs ADD CONSTRAINT ck_delivery_jobs_status CHECK (
    status IN (
        'CREATED','SEARCHING_DRIVER','DRIVER_ASSIGNED','DRIVER_ACCEPTED','DRIVER_TO_SHOP',
        'ARRIVED_AT_SHOP','PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER',
        'RETURN_PENDING','DELIVERED','CANCELLED','FAILED','EXPIRED'
    )
);
COMMIT;
