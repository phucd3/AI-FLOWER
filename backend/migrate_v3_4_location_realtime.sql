BEGIN;

ALTER TABLE shops ADD COLUMN IF NOT EXISTS latitude NUMERIC(10,7);
ALTER TABLE shops ADD COLUMN IF NOT EXISTS longitude NUMERIC(10,7);
ALTER TABLE shops ADD COLUMN IF NOT EXISTS location_updated_at TIMESTAMP NULL;

ALTER TABLE customer_addresses ADD COLUMN IF NOT EXISTS latitude NUMERIC(10,7);
ALTER TABLE customer_addresses ADD COLUMN IF NOT EXISTS longitude NUMERIC(10,7);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_latitude NUMERIC(10,7);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_longitude NUMERIC(10,7);
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS recipient_latitude NUMERIC(10,7);
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS recipient_longitude NUMERIC(10,7);

ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS location_updated_at TIMESTAMP NULL;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_shops_latitude') THEN ALTER TABLE shops ADD CONSTRAINT ck_shops_latitude CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_shops_longitude') THEN ALTER TABLE shops ADD CONSTRAINT ck_shops_longitude CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_customer_addresses_latitude') THEN ALTER TABLE customer_addresses ADD CONSTRAINT ck_customer_addresses_latitude CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_customer_addresses_longitude') THEN ALTER TABLE customer_addresses ADD CONSTRAINT ck_customer_addresses_longitude CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_orders_shipping_latitude') THEN ALTER TABLE orders ADD CONSTRAINT ck_orders_shipping_latitude CHECK (shipping_latitude IS NULL OR shipping_latitude BETWEEN -90 AND 90); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_orders_shipping_longitude') THEN ALTER TABLE orders ADD CONSTRAINT ck_orders_shipping_longitude CHECK (shipping_longitude IS NULL OR shipping_longitude BETWEEN -180 AND 180); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_deliveries_recipient_latitude') THEN ALTER TABLE deliveries ADD CONSTRAINT ck_deliveries_recipient_latitude CHECK (recipient_latitude IS NULL OR recipient_latitude BETWEEN -90 AND 90); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_deliveries_recipient_longitude') THEN ALTER TABLE deliveries ADD CONSTRAINT ck_deliveries_recipient_longitude CHECK (recipient_longitude IS NULL OR recipient_longitude BETWEEN -180 AND 180); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_driver_profiles_latitude') THEN ALTER TABLE driver_profiles ADD CONSTRAINT ck_driver_profiles_latitude CHECK (current_lat IS NULL OR current_lat BETWEEN -90 AND 90); END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_driver_profiles_longitude') THEN ALTER TABLE driver_profiles ADD CONSTRAINT ck_driver_profiles_longitude CHECK (current_lng IS NULL OR current_lng BETWEEN -180 AND 180); END IF;
END $$;

CREATE TABLE IF NOT EXISTS driver_locations (
  id SERIAL PRIMARY KEY,
  driver_id INTEGER NOT NULL REFERENCES driver_profiles(id) ON DELETE CASCADE,
  latitude NUMERIC(10,7) NOT NULL CHECK (latitude >= -90 AND latitude <= 90),
  longitude NUMERIC(10,7) NOT NULL CHECK (longitude >= -180 AND longitude <= 180),
  recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_driver_locations_driver_id ON driver_locations(driver_id);
CREATE INDEX IF NOT EXISTS ix_driver_locations_recorded_at ON driver_locations(recorded_at);
CREATE INDEX IF NOT EXISTS ix_driver_locations_driver_recorded ON driver_locations(driver_id, recorded_at DESC);

COMMIT;
