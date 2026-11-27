-- Shop-based Seller Orders and Delivery ownership.
-- Safe to rerun. This script intentionally aborts if a historical SellerOrder
-- cannot be tied to one seller-owned shop. Map/split those rows manually first.
BEGIN;

ALTER TABLE seller_orders ADD COLUMN IF NOT EXISTS shop_id INTEGER;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS shop_id INTEGER;
ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS shop_id INTEGER;

UPDATE order_items oi
SET shop_id = p.shop_id
FROM products p
WHERE oi.shop_id IS NULL AND p.id = oi.product_id;

WITH shop_mapping AS (
    SELECT so.id, MIN(p.shop_id) AS shop_id
    FROM seller_orders so
    JOIN order_items oi ON oi.order_id = so.order_id AND oi.seller_id = so.seller_id
    JOIN products p ON p.id = oi.product_id
    JOIN shops s ON s.id = p.shop_id
    WHERE so.shop_id IS NULL
    GROUP BY so.id
    HAVING COUNT(DISTINCT p.shop_id) = 1 AND BOOL_AND(s.seller_id = so.seller_id)
)
UPDATE seller_orders so
SET shop_id = shop_mapping.shop_id
FROM shop_mapping
WHERE so.id = shop_mapping.id;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM seller_orders WHERE shop_id IS NULL) THEN
        RAISE EXCEPTION 'Shop mapping required: seller_orders contain rows without exactly one verifiable shop. Map/split those orders manually, then rerun.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM seller_orders GROUP BY order_id, shop_id HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION 'Shop mapping required: duplicate seller_orders exist for one order and shop; resolve them manually, then rerun.';
    END IF;
END $$;

UPDATE deliveries d
SET shop_id = so.shop_id
FROM seller_orders so
WHERE d.shop_id IS NULL AND d.seller_order_id = so.id;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM order_items WHERE shop_id IS NULL) THEN
        RAISE EXCEPTION 'Shop mapping required: order_items contain products without a shop.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM deliveries d JOIN seller_orders so ON so.id = d.seller_order_id
        WHERE d.shop_id IS NULL OR d.shop_id <> so.shop_id
    ) THEN
        RAISE EXCEPTION 'Shop mapping required: delivery shop does not match its seller order.';
    END IF;
END $$;

ALTER TABLE seller_orders ALTER COLUMN shop_id SET NOT NULL;
ALTER TABLE order_items ALTER COLUMN shop_id SET NOT NULL;
ALTER TABLE deliveries ALTER COLUMN shop_id SET NOT NULL;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_seller_orders_shop_id_shops' AND conrelid = 'seller_orders'::regclass) THEN
        ALTER TABLE seller_orders ADD CONSTRAINT fk_seller_orders_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_order_items_shop_id_shops' AND conrelid = 'order_items'::regclass) THEN
        ALTER TABLE order_items ADD CONSTRAINT fk_order_items_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_deliveries_shop_id_shops' AND conrelid = 'deliveries'::regclass) THEN
        ALTER TABLE deliveries ADD CONSTRAINT fk_deliveries_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_seller_orders_shop_id ON seller_orders(shop_id);
CREATE INDEX IF NOT EXISTS ix_order_items_shop_id ON order_items(shop_id);
CREATE INDEX IF NOT EXISTS ix_deliveries_shop_id ON deliveries(shop_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_seller_orders_order_shop ON seller_orders(order_id, shop_id);

COMMIT;
