-- migrate_v2_1_delivery_zones_capacity.sql
-- PostgreSQL migration for delivery_zones and delivery_capacity tables
-- Part of AI FLOWER Sprint 2: Delivery Database Configuration
-- Idempotent: safe to run multiple times (ON CONFLICT DO NOTHING)

-- ============================================================
-- 1. Create delivery_zones table
--    Defines geographic delivery zones per shop with radius and pricing
-- ============================================================

CREATE TABLE IF NOT EXISTS delivery_zones (
    id SERIAL PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    zone_name VARCHAR(100) NOT NULL,
    radius_km NUMERIC(6,2) NOT NULL CHECK (radius_km > 0),
    pricing_modifier NUMERIC(5,2) NOT NULL DEFAULT 1.00 CHECK (pricing_modifier > 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    
    -- Constraints
    CONSTRAINT uq_delivery_zones_shop_zone UNIQUE (shop_id, zone_name),
    CONSTRAINT ck_delivery_zones_radius_positive CHECK (radius_km > 0),
    CONSTRAINT ck_delivery_zones_modifier_positive CHECK (pricing_modifier > 0)
);

-- Comment: Table stores per-shop delivery zones. Each shop can have multiple zones
-- (e.g., "standard", "express", "same-day"). Zones overlap intentionally —
-- eligibility is checked per-shop and the most specific/appropriate zone applies.

-- ============================================================
-- 2. Populate default zones for existing shops
--    Shops with delivery_radius_km configured get a default "standard" zone
-- ============================================================

INSERT INTO delivery_zones (shop_id, zone_name, radius_km, pricing_modifier, is_active)
SELECT
    s.id,
    'standard',
    COALESCE(s.delivery_radius_km, 5.00)::numeric(6,2),
    1.00::numeric(5,2),
    TRUE
FROM shops s
WHERE s.delivery_radius_km IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM delivery_zones dz WHERE dz.shop_id = s.id AND dz.zone_name = 'standard'
  )
ON CONFLICT (shop_id, zone_name) DO NOTHING;

-- ============================================================
-- 3. Create delivery_capacity view (virtual — tracks per-slot capacity)
--    This view shows remaining capacity per shop per time slot
--    by counting active (non-CANCELLED, non-DELIVERED) deliveries
-- ============================================================

CREATE OR REPLACE VIEW delivery_capacity AS
SELECT
    ds.shop_id,
    ds.time_slot,
    ds.capacity AS total_capacity,
    COALESCE(
        (SELECT COUNT(*)
         FROM deliveries d
         WHERE d.shop_id = ds.shop_id
           AND d.delivery_date = CURRENT_DATE
           AND d.time_slot = ds.time_slot
           AND d.status NOT IN ('CANCELLED', 'DELIVERED')
        ), 0
    ) AS reserved_capacity,
    (ds.capacity - COALESCE(
        (SELECT COUNT(*)
         FROM deliveries d
         WHERE d.shop_id = ds.shop_id
           AND d.delivery_date = CURRENT_DATE
           AND d.time_slot = ds.time_slot
           AND d.status NOT IN ('CANCELLED', 'DELIVERED')
        ), 0
    )) AS remaining_capacity
FROM delivery_slots ds
WHERE ds.is_active = TRUE;

-- Comment: The delivery_capacity view provides real-time remaining capacity
-- for each active delivery slot. If a shop has no slot configuration, the
-- view will return no rows for that shop (sellers must configure slots via
-- the API: GET/PUT /api/v1/seller/shop/delivery-slots).

-- ============================================================
-- 4. Indexes for performance
-- ============================================================

CREATE INDEX IF NOT EXISTS idx_delivery_zones_shop_id ON delivery_zones(shop_id);
CREATE INDEX IF NOT EXISTS idx_delivery_zones_active ON delivery_zones(shop_id, is_active);
CREATE INDEX IF NOT EXISTS idx_delivery_slots_shop_time ON delivery_slots(shop_id, time_slot);

-- ============================================================
-- End of migration
-- ============================================================