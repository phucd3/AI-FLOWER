BEGIN;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_enabled BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_radius_km NUMERIC(6,2);
ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_fee NUMERIC(12,2) NOT NULL DEFAULT 20000;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_capacity INTEGER NOT NULL DEFAULT 5;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS fast_enabled BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS scheduled_enabled BOOLEAN NOT NULL DEFAULT TRUE;
CREATE TABLE IF NOT EXISTS delivery_slots (
  id SERIAL PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  time_slot VARCHAR(40) NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  capacity INTEGER NULL,
  CONSTRAINT uq_delivery_slots_shop_slot UNIQUE (shop_id, time_slot),
  CONSTRAINT ck_delivery_slots_capacity_positive CHECK (capacity IS NULL OR capacity > 0)
);
CREATE INDEX IF NOT EXISTS ix_delivery_slots_shop_id ON delivery_slots(shop_id);
INSERT INTO delivery_slots (shop_id, time_slot, is_active, capacity)
SELECT s.id, slot.time_slot, TRUE, NULL FROM shops s
CROSS JOIN (VALUES ('08:00-09:00'),('09:00-10:00'),('10:00-11:00'),('11:00-12:00'),
 ('13:00-14:00'),('14:00-15:00'),('15:00-16:00'),('16:00-17:00'),
 ('17:00-18:00'),('18:00-19:00'),('19:00-20:00'),('20:00-21:00')) AS slot(time_slot)
ON CONFLICT (shop_id, time_slot) DO NOTHING;
COMMIT;
