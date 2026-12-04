-- Refuse destructive rollback after financial use. Restore isolation is handled outside SQL.
DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'W02 requires a disposable TEST database';
    END IF;
    LOCK TABLE public.customer_wallet_fundings, public.payment_funding_reviews,
               public.payment_policy_activity IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.customer_wallet_fundings
               WHERE policy_rule_ids IS NOT NULL OR amount_vnd NOT BETWEEN 10000 AND 1000000)
       OR EXISTS (SELECT FROM public.payment_funding_reviews)
       OR EXISTS (SELECT FROM public.payment_policy_activity)
       OR EXISTS (SELECT FROM public.payment_policy_rules) THEN
        RAISE EXCEPTION 'W02 financial history exists; use a compatible image or forward fix';
    END IF;
END
$guard$;

DROP TABLE public.payment_policy_activity, public.payment_funding_reviews, public.payment_policy_rules;
DROP FUNCTION public.check_payment_policy_publication();
DROP INDEX public.ix_wallet_funding_policy_time;
ALTER TABLE public.customer_wallet_fundings
    DROP CONSTRAINT ck_wallet_funding_positive,
    DROP CONSTRAINT ck_wallet_funding_policy_owner,
    DROP COLUMN policy_owner_role,
    DROP COLUMN policy_rule_ids,
    DROP COLUMN policy_applied_at,
    ADD CONSTRAINT customer_wallet_fundings_amount_vnd_check CHECK (amount_vnd BETWEEN 10000 AND 1000000);
