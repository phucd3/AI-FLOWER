-- Orthogonal material and dated-sale dimensions; no legacy classification/backfill.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059,1517);
ALTER TABLE public.products ADD COLUMN IF NOT EXISTS material_type varchar(20);
ALTER TABLE public.inventory_batches ADD COLUMN IF NOT EXISTS sale_date date;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.products'::regclass AND conname='ck_product_material_type') THEN
 ALTER TABLE public.products ADD CONSTRAINT ck_product_material_type CHECK(material_type IS NULL OR material_type IN ('FRESH','WAX','DRIED','ARTIFICIAL','GIFT'));
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.inventory_batches'::regclass AND conname='ck_inventory_batch_sale_date') THEN
 ALTER TABLE public.inventory_batches ADD CONSTRAINT ck_inventory_batch_sale_date CHECK(sale_date IS NULL OR sale_date<=expires_at);
 END IF;
END $$;
COMMIT;
