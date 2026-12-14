-- TEST preparation only; do not run on Academic or LIVE.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059,1519);
CREATE TABLE IF NOT EXISTS public.external_shipping_tariffs (
	id VARCHAR(32) NOT NULL,
	shop_id INTEGER NOT NULL,
	actor_id INTEGER NOT NULL,
	carrier VARCHAR(8) NOT NULL,
	service VARCHAR(32) NOT NULL,
	region_version VARCHAR(20) NOT NULL,
	origin_code VARCHAR(2) NOT NULL,
	destination_code VARCHAR(2) NOT NULL,
	included_g INTEGER NOT NULL,
	step_g INTEGER NOT NULL,
	max_billable_g INTEGER NOT NULL,
	divisor INTEGER NOT NULL,
	max_length_mm INTEGER NOT NULL,
	max_width_mm INTEGER NOT NULL,
	max_height_mm INTEGER NOT NULL,
	base_fee_vnd INTEGER NOT NULL,
	step_fee_vnd INTEGER NOT NULL,
	eta_min_days INTEGER NOT NULL,
	eta_max_days INTEGER NOT NULL,
	starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
	starts_immediately BOOLEAN DEFAULT 'false' NOT NULL,
	ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	reason VARCHAR(1000) NOT NULL,
	idempotency_key VARCHAR(80) NOT NULL,
	request_fingerprint VARCHAR(64) NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_external_tariff_actor_key UNIQUE (actor_id, idempotency_key),
	CONSTRAINT ck_external_tariff_carrier CHECK (carrier IN ('SPX','GHTK','GHN','JT')),
	CONSTRAINT ck_external_tariff_regions CHECK (region_version='VN-19-2025'),
	CONSTRAINT ck_external_tariff_region_codes CHECK (origin_code IN ('01','04','08','11','12','14','15','19','20','22','24','25','31','33','37','38','40','42','44','46','48','51','52','56','66','68','75','79','80','82','86','91','92','96') AND destination_code IN ('01','04','08','11','12','14','15','19','20','22','24','25','31','33','37','38','40','42','44','46','48','51','52','56','66','68','75','79','80','82','86','91','92','96')),
	CONSTRAINT ck_external_tariff_window CHECK (ends_at>starts_at AND starts_at>=created_at),
	CONSTRAINT ck_external_tariff_mass CHECK (included_g BETWEEN 1 AND max_billable_g AND max_billable_g<=100000 AND step_g BETWEEN 1 AND 100000 AND divisor BETWEEN 1000 AND 10000),
	CONSTRAINT ck_external_tariff_fee CHECK (base_fee_vnd BETWEEN 0 AND 100000000 AND step_fee_vnd BETWEEN 0 AND 100000000),
	CONSTRAINT ck_external_tariff_eta CHECK (eta_min_days BETWEEN 1 AND eta_max_days AND eta_max_days<=30),
	CONSTRAINT ck_external_tariff_dimensions CHECK (max_length_mm BETWEEN 1 AND 5000 AND max_width_mm BETWEEN 1 AND 5000 AND max_height_mm BETWEEN 1 AND 5000),
	CONSTRAINT ck_external_tariff_text CHECK (length(reason) BETWEEN 5 AND 1000 AND length(service) BETWEEN 2 AND 32),
	FOREIGN KEY(shop_id) REFERENCES shops (id),
	FOREIGN KEY(actor_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_external_shipping_tariffs_shop_id ON external_shipping_tariffs (shop_id);
CREATE TABLE IF NOT EXISTS public.external_tariff_retirements (
	tariff_id VARCHAR(32) NOT NULL,
	actor_id INTEGER NOT NULL,
	retired_at TIMESTAMP WITH TIME ZONE NOT NULL,
	reason VARCHAR(1000) NOT NULL,
	idempotency_key VARCHAR(80) NOT NULL,
	request_fingerprint VARCHAR(64) NOT NULL,
	PRIMARY KEY (tariff_id),
	CONSTRAINT uq_external_retirement_actor_key UNIQUE (actor_id, idempotency_key),
	CONSTRAINT ck_external_retirement_reason CHECK (length(reason) BETWEEN 5 AND 1000),
	FOREIGN KEY(tariff_id) REFERENCES external_shipping_tariffs (id),
	FOREIGN KEY(actor_id) REFERENCES users (id)
);
CREATE OR REPLACE FUNCTION public.protect_external_tariff() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE chosen_shop integer;
BEGIN
 IF TG_OP!='INSERT' THEN RAISE EXCEPTION 'External tariff history is append-only'; END IF;
 IF TG_TABLE_NAME='external_shipping_tariffs' THEN chosen_shop:=NEW.shop_id;
 ELSE SELECT shop_id INTO chosen_shop FROM public.external_shipping_tariffs WHERE id=NEW.tariff_id;
 END IF;
 PERFORM 1 FROM public.shops WHERE id=chosen_shop FOR UPDATE;
 IF NOT EXISTS(SELECT 1 FROM public.shops s JOIN public.sellers v ON v.id=s.seller_id
    JOIN public.users u ON u.id=v.user_id WHERE s.id=chosen_shop AND s.status='ACTIVE'
    AND u.id=NEW.actor_id AND u.role='SELLER' AND u.status='ACTIVE')
 THEN RAISE EXCEPTION 'Active Shop owner required for external tariff'; END IF;
 IF TG_TABLE_NAME='external_shipping_tariffs' THEN
  NEW.created_at:=clock_timestamp();
  IF NEW.starts_immediately THEN NEW.starts_at:=NEW.created_at;
  ELSIF NEW.starts_at<NEW.created_at THEN RAISE EXCEPTION 'External tariff cannot start before insertion' USING ERRCODE='PFT01'; END IF;
  IF NEW.service !~ '^[A-Z][A-Z0-9_]{1,31}$'
     OR NEW.id !~ '^[0-9a-f]{32}$' OR NEW.request_fingerprint !~ '^[0-9a-f]{64}$'
     OR NEW.idempotency_key !~ '^[A-Za-z0-9_.:-]{12,80}$'
     OR NEW.base_fee_vnd+ceil(greatest(0,NEW.max_billable_g-NEW.included_g)::numeric/NEW.step_g)*NEW.step_fee_vnd>100000000
  THEN RAISE EXCEPTION 'Invalid nonretroactive external tariff'; END IF;
  IF EXISTS(SELECT 1 FROM public.external_shipping_tariffs t LEFT JOIN public.external_tariff_retirements r ON r.tariff_id=t.id
     WHERE t.shop_id=NEW.shop_id AND t.carrier=NEW.carrier AND t.service=NEW.service
       AND t.origin_code=NEW.origin_code AND t.destination_code=NEW.destination_code
       AND greatest(NEW.starts_at,t.starts_at)<least(NEW.ends_at,t.ends_at,coalesce(r.retired_at,t.ends_at)))
  THEN RAISE EXCEPTION 'Overlapping external tariff window'; END IF;
 ELSE
  -- A retirement can never erase or move historical applicability backwards.
  NEW.retired_at:=clock_timestamp();
  IF NEW.request_fingerprint !~ '^[0-9a-f]{64}$' OR NEW.idempotency_key !~ '^[A-Za-z0-9_.:-]{12,80}$'
  THEN RAISE EXCEPTION 'Invalid external tariff retirement'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS external_tariff_append_only ON public.external_shipping_tariffs;
CREATE TRIGGER external_tariff_append_only BEFORE INSERT OR UPDATE OR DELETE ON public.external_shipping_tariffs
FOR EACH ROW EXECUTE FUNCTION public.protect_external_tariff();
DROP TRIGGER IF EXISTS external_tariff_retirement_append_only ON public.external_tariff_retirements;
CREATE TRIGGER external_tariff_retirement_append_only BEFORE INSERT OR UPDATE OR DELETE ON public.external_tariff_retirements
FOR EACH ROW EXECUTE FUNCTION public.protect_external_tariff();
REVOKE ALL ON public.external_shipping_tariffs,public.external_tariff_retirements FROM PUBLIC;
REVOKE ALL ON FUNCTION public.protect_external_tariff() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.protect_external_tariff() TO flower_commercial_api;
REVOKE ALL ON public.external_shipping_tariffs,public.external_tariff_retirements FROM flower_commercial_api;
GRANT SELECT,INSERT ON public.external_shipping_tariffs,public.external_tariff_retirements TO flower_commercial_api;
COMMIT;
