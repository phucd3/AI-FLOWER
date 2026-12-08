DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'W08.4 requires a disposable TEST database';
    END IF;
    LOCK TABLE public.w03_funding_resolution, public.w084_review_verification IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.w084_review_verification) THEN
        RAISE EXCEPTION 'W08.4 verification history requires forward recovery';
    END IF;
END
$guard$;
DROP TRIGGER w084_distinct_review_checker ON public.w03_funding_resolution;
DROP FUNCTION public.w084_check_review_decision();
REVOKE INSERT(id,provider,transaction_id,action,request_key,maker_id,maker_reason,maker_evidence)
    ON public.w03_funding_resolution FROM flower_commercial_api;
GRANT INSERT ON public.w03_funding_resolution TO flower_commercial_api;
ALTER TABLE public.w03_funding_resolution DROP CONSTRAINT w084_distinct_decision_actors;
ALTER TABLE public.w03_funding_resolution DROP COLUMN decided_evidence_version;
ALTER TABLE public.w03_funding_resolution ADD CONSTRAINT w03_distinct_decision_actors CHECK (
    checker_id IS NULL OR (checker_id <> maker_id AND nullif(trim(checker_reason),'') IS NOT NULL
        AND nullif(trim(checker_evidence),'') IS NOT NULL)
);
DROP FUNCTION public.w084_lock_review_control();
DROP TABLE public.w084_review_control, public.w084_review_verification;
