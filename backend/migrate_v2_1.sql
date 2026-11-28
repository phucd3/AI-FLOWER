-- AI FLOWER Marketplace v2.1: one-hour delivery windows
-- Non-destructive migration for existing PostgreSQL databases.
ALTER TABLE orders ALTER COLUMN requested_time_slot SET DEFAULT '17:00-18:00';
ALTER TABLE deliveries ALTER COLUMN time_slot SET DEFAULT '17:00-18:00';

-- Existing orders/deliveries keep their historical time slots.
-- New checkout requests are restricted by the API to one-hour windows.
