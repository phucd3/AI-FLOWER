BEGIN;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS driver_earning_rate NUMERIC(5,4) NOT NULL DEFAULT 0.8000;
CREATE TABLE IF NOT EXISTS driver_profiles (
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  full_name VARCHAR(120) NOT NULL,
  phone VARCHAR(30) NOT NULL UNIQUE,
  vehicle_type VARCHAR(40), vehicle_number VARCHAR(40),
  status VARCHAR(20) NOT NULL DEFAULT 'OFFLINE',
  current_lat NUMERIC(10,7), current_lng NUMERIC(10,7),
  rating NUMERIC(3,2) NOT NULL DEFAULT 5.00,
  total_deliveries INTEGER NOT NULL DEFAULT 0,
  total_earnings NUMERIC(12,2) NOT NULL DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT ck_driver_profiles_status CHECK (status IN ('OFFLINE','AVAILABLE','BUSY','SUSPENDED')),
  CONSTRAINT ck_driver_profiles_rating CHECK (rating >= 0 AND rating <= 5),
  CONSTRAINT ck_driver_profiles_totals CHECK (total_deliveries >= 0 AND total_earnings >= 0)
);
CREATE INDEX IF NOT EXISTS ix_driver_profiles_user_id ON driver_profiles(user_id);
CREATE INDEX IF NOT EXISTS ix_driver_profiles_phone ON driver_profiles(phone);
CREATE INDEX IF NOT EXISTS ix_driver_profiles_status ON driver_profiles(status);
CREATE TABLE IF NOT EXISTS delivery_jobs (
  id SERIAL PRIMARY KEY,
  delivery_id INTEGER NOT NULL UNIQUE REFERENCES deliveries(id) ON DELETE CASCADE,
  driver_id INTEGER REFERENCES driver_profiles(id) ON DELETE SET NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'CREATED',
  assigned_at TIMESTAMP, accepted_at TIMESTAMP, picked_up_at TIMESTAMP, delivered_at TIMESTAMP,
  rejected_driver_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  otp_hash VARCHAR(64), otp_expires_at TIMESTAMP, otp_attempts INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT ck_delivery_jobs_status CHECK (status IN ('CREATED','SEARCHING_DRIVER','DRIVER_ASSIGNED','DRIVER_ACCEPTED','DRIVER_TO_SHOP','ARRIVED_AT_SHOP','PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','DELIVERED','CANCELLED','FAILED','EXPIRED')),
  CONSTRAINT ck_delivery_jobs_otp_attempts CHECK (otp_attempts >= 0 AND otp_attempts <= 5)
);
CREATE INDEX IF NOT EXISTS ix_delivery_jobs_delivery_id ON delivery_jobs(delivery_id);
CREATE INDEX IF NOT EXISTS ix_delivery_jobs_driver_id ON delivery_jobs(driver_id);
CREATE INDEX IF NOT EXISTS ix_delivery_jobs_status ON delivery_jobs(status);
CREATE TABLE IF NOT EXISTS delivery_events (
  id SERIAL PRIMARY KEY,
  delivery_id INTEGER NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
  delivery_job_id INTEGER NOT NULL REFERENCES delivery_jobs(id) ON DELETE CASCADE,
  event_type VARCHAR(40) NOT NULL,
  from_status VARCHAR(32), to_status VARCHAR(32) NOT NULL,
  actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_delivery_events_delivery_id ON delivery_events(delivery_id);
CREATE INDEX IF NOT EXISTS ix_delivery_events_delivery_job_id ON delivery_events(delivery_job_id);
CREATE INDEX IF NOT EXISTS ix_delivery_events_event_type ON delivery_events(event_type);
CREATE INDEX IF NOT EXISTS ix_delivery_events_actor_user_id ON delivery_events(actor_user_id);
CREATE INDEX IF NOT EXISTS ix_delivery_events_created_at ON delivery_events(created_at);
CREATE TABLE IF NOT EXISTS driver_earnings (
  id SERIAL PRIMARY KEY,
  delivery_job_id INTEGER NOT NULL UNIQUE REFERENCES delivery_jobs(id) ON DELETE CASCADE,
  driver_id INTEGER NOT NULL REFERENCES driver_profiles(id),
  delivery_fee NUMERIC(12,2) NOT NULL,
  driver_amount NUMERIC(12,2) NOT NULL,
  platform_amount NUMERIC(12,2) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_driver_earnings_delivery_job_id ON driver_earnings(delivery_job_id);
CREATE INDEX IF NOT EXISTS ix_driver_earnings_driver_id ON driver_earnings(driver_id);
INSERT INTO delivery_jobs(delivery_id, status, rejected_driver_ids, otp_attempts)
SELECT id, 'CREATED', '[]'::jsonb, 0 FROM deliveries
ON CONFLICT (delivery_id) DO NOTHING;
INSERT INTO delivery_events(delivery_id, delivery_job_id, event_type, from_status, to_status, metadata)
SELECT j.delivery_id, j.id, 'LEGACY_IMPORTED', NULL, 'CREATED', '{"source":"v3.3 migration"}'::jsonb
FROM delivery_jobs j
WHERE NOT EXISTS (SELECT 1 FROM delivery_events e WHERE e.delivery_job_id=j.id);
COMMIT;

