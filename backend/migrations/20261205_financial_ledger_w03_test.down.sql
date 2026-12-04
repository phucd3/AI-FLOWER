DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'W03 requires a disposable TEST database';
    END IF;
    LOCK TABLE public.w03_custody_checkpoint, public.w03_refund_consent, public.w03_external_proof,
        public.w03_funding_resolution, public.w03_journal, public.w03_seller_capital_case, public.w03_callback_inbox IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM public.w03_custody_checkpoint) OR EXISTS (SELECT FROM public.w03_refund_consent)
       OR EXISTS (SELECT FROM public.w03_external_proof) OR EXISTS (SELECT FROM public.w03_funding_resolution)
       OR EXISTS (SELECT FROM public.w03_callback_inbox) OR EXISTS (SELECT FROM public.w03_journal) OR EXISTS (SELECT FROM public.w03_seller_capital_case) THEN
        RAISE EXCEPTION 'W03 financial evidence exists; preserve it and use a compatible image or forward fix';
    END IF;
END
$guard$;
DROP TABLE public.w03_callback_inbox, public.w03_seller_capital_case, public.w03_journal, public.w03_external_proof, public.w03_funding_resolution,
    public.w03_refund_consent, public.w03_custody_checkpoint;
DROP FUNCTION public.w03_guard_terminal_decision();
