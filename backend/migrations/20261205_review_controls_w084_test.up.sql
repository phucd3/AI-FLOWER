DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST')
       OR to_regclass('public.w03_funding_resolution') IS NULL THEN
        RAISE EXCEPTION 'W08.4 requires a disposable W03 TEST database';
    END IF;
END
$guard$;

CREATE TABLE public.w084_review_control (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    release_enabled boolean NOT NULL DEFAULT false,
    return_enabled boolean NOT NULL DEFAULT false
);
INSERT INTO public.w084_review_control DEFAULT VALUES;

-- The final decision holds a shared row lock until commit. Runtime can read
-- the switch and acquire that lock, while only the DB operator can change it.
CREATE FUNCTION public.w084_lock_review_control() RETURNS boolean[]
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $gate$
    SELECT ARRAY[release_enabled, return_enabled] FROM public.w084_review_control
    WHERE singleton FOR SHARE
$gate$;
REVOKE ALL ON FUNCTION public.w084_lock_review_control() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.w084_lock_review_control() TO flower_commercial_api;

CREATE TABLE public.w084_review_verification (
    case_id uuid NOT NULL REFERENCES public.w03_funding_resolution(id),
    version integer NOT NULL CHECK (version > 0),
    request_key uuid NOT NULL,
    verifier_id integer NOT NULL REFERENCES public.users(id),
    reason varchar(100) NOT NULL,
    evidence varchar(100) NOT NULL,
    fingerprint varchar(64) NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    verified_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > verified_at),
    PRIMARY KEY (case_id, version),
    UNIQUE (case_id, request_key)
);
REVOKE ALL ON public.w084_review_control, public.w084_review_verification FROM PUBLIC, flower_commercial_api;
GRANT SELECT ON public.w084_review_control TO flower_commercial_api;
GRANT SELECT, INSERT ON public.w084_review_verification TO flower_commercial_api;

ALTER TABLE public.w03_funding_resolution ADD COLUMN decided_evidence_version integer;
ALTER TABLE public.w03_funding_resolution ADD CONSTRAINT w084_decision_verification
    FOREIGN KEY (id, decided_evidence_version) REFERENCES public.w084_review_verification(case_id, version);
GRANT UPDATE(decided_evidence_version) ON public.w03_funding_resolution TO flower_commercial_api;
REVOKE INSERT ON public.w03_funding_resolution FROM flower_commercial_api;
GRANT INSERT(id,provider,transaction_id,action,request_key,maker_id,maker_reason,maker_evidence)
    ON public.w03_funding_resolution TO flower_commercial_api;

DO $replace$
DECLARE original_check name;
BEGIN
    SELECT conname INTO STRICT original_check FROM pg_constraint
    WHERE conrelid='public.w03_funding_resolution'::regclass AND contype='c'
      AND position('checker_id <> maker_id' IN pg_get_constraintdef(oid))>0;
    EXECUTE 'ALTER TABLE public.w03_funding_resolution DROP CONSTRAINT ' || quote_ident(original_check);
END
$replace$;
ALTER TABLE public.w03_funding_resolution ADD CONSTRAINT w084_distinct_decision_actors CHECK (
    checker_id IS NULL OR (nullif(trim(checker_reason),'') IS NOT NULL
    AND nullif(trim(checker_evidence),'') IS NOT NULL
    AND (decided_evidence_version IS NOT NULL OR checker_id <> maker_id))
);

CREATE FUNCTION public.w084_check_review_decision() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $verify$
DECLARE checked record;
BEGIN
    IF NEW.status IN ('RELEASED','RETURNED','REJECTED') THEN
        SELECT version,verifier_id INTO checked FROM public.w084_review_verification
        WHERE case_id=NEW.id ORDER BY version DESC LIMIT 1;
        IF NOT FOUND AND NEW.status='REJECTED' AND NEW.decided_evidence_version IS NULL THEN
            RETURN NEW;
        END IF;
        IF NOT FOUND OR NEW.decided_evidence_version IS DISTINCT FROM checked.version
           OR NEW.checker_id = checked.verifier_id THEN
            RAISE EXCEPTION 'W08.4 decision must bind the current independent verification';
        END IF;
    END IF;
    RETURN NEW;
END
$verify$;
REVOKE ALL ON FUNCTION public.w084_check_review_decision() FROM PUBLIC;
CREATE TRIGGER w084_distinct_review_checker BEFORE UPDATE OF status ON public.w03_funding_resolution
FOR EACH ROW EXECUTE FUNCTION public.w084_check_review_decision();
