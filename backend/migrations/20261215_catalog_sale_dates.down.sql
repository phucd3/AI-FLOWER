BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.products WHERE material_type IS NOT NULL) OR EXISTS(SELECT 1 FROM public.inventory_batches WHERE sale_date IS NOT NULL) THEN
 RAISE EXCEPTION 'Material/sale-date history exists; keep additive schema for application rollback';
 END IF;
END $$;
ALTER TABLE public.products DROP CONSTRAINT IF EXISTS ck_product_material_type;
ALTER TABLE public.inventory_batches DROP CONSTRAINT IF EXISTS ck_inventory_batch_sale_date;
ALTER TABLE public.products DROP COLUMN IF EXISTS material_type;
ALTER TABLE public.inventory_batches DROP COLUMN IF EXISTS sale_date;
COMMIT;
