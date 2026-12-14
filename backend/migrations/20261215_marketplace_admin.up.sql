-- Additive: account audit and in-app notices only. No financial/history rewrite.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1515);

CREATE TABLE IF NOT EXISTS public.admin_operation_audits (
    id serial PRIMARY KEY,
    actor_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    target_user_id integer REFERENCES public.users(id) ON DELETE RESTRICT,
    action varchar(24) NOT NULL,
    subject_type varchar(32) NOT NULL DEFAULT 'ACCOUNT',
    subject_id varchar(80),
    reason varchar(1000) NOT NULL,
    idempotency_key varchar(80) NOT NULL,
    payload_fingerprint varchar(64) NOT NULL,
    before_json json NOT NULL,
    after_json json NOT NULL,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_admin_operation_actor_key UNIQUE(actor_id, idempotency_key),
    CONSTRAINT ck_admin_operation_action CHECK(action IN ('LOCK','UNLOCK','DISABLE','UPDATE_PROFILE','NOTIFY','LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE')),
    CONSTRAINT ck_admin_operation_reason CHECK(length(btrim(reason)) BETWEEN 5 AND 1000),
    CONSTRAINT ck_admin_operation_target CHECK((action='NOTIFY') = (target_user_id IS NULL)),
    CONSTRAINT ck_admin_operation_key CHECK(idempotency_key ~ '^[A-Za-z0-9_.:-]{12,80}$'),
    CONSTRAINT ck_admin_operation_fingerprint CHECK(payload_fingerprint ~ '^[0-9a-f]{64}$')
);
CREATE INDEX IF NOT EXISTS ix_admin_operation_audits_actor_id ON public.admin_operation_audits(actor_id);
CREATE INDEX IF NOT EXISTS ix_admin_operation_audits_target_user_id ON public.admin_operation_audits(target_user_id);
CREATE INDEX IF NOT EXISTS ix_admin_operation_audits_created_at ON public.admin_operation_audits(created_at);

CREATE TABLE IF NOT EXISTS public.operation_notifications (
    id serial PRIMARY KEY,
    audit_id integer NOT NULL REFERENCES public.admin_operation_audits(id) ON DELETE RESTRICT,
    recipient_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    title varchar(160) NOT NULL,
    body text NOT NULL,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    read_at timestamp,
    CONSTRAINT uq_operation_notification_recipient UNIQUE(audit_id, recipient_id),
    CONSTRAINT ck_operation_notification_title CHECK(length(btrim(title)) BETWEEN 2 AND 160),
    CONSTRAINT ck_operation_notification_body CHECK(length(btrim(body)) BETWEEN 5 AND 1000),
    CONSTRAINT ck_operation_notification_read CHECK(read_at IS NULL OR read_at >= created_at)
);
CREATE INDEX IF NOT EXISTS ix_operation_notifications_audit_id ON public.operation_notifications(audit_id);
CREATE INDEX IF NOT EXISTS ix_operation_notifications_recipient_id ON public.operation_notifications(recipient_id);
CREATE INDEX IF NOT EXISTS ix_operation_notifications_created_at ON public.operation_notifications(created_at);

CREATE OR REPLACE FUNCTION public.protect_admin_operation_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog, public AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Account operation history is append-only';
    END IF;
    IF NEW.action='LOCATION_CONFIRM' THEN
        IF NEW.actor_id IS DISTINCT FROM NEW.target_user_id OR NOT EXISTS(
            SELECT 1 FROM public.users WHERE id=NEW.actor_id AND role IN ('CUSTOMER','SELLER') AND status='ACTIVE'
        ) THEN RAISE EXCEPTION 'An active location owner is required'; END IF;
    ELSIF NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.actor_id AND role='ADMIN' AND status='ACTIVE') THEN
        RAISE EXCEPTION 'An active Admin is required';
    END IF;
    IF NEW.action IN ('LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE') THEN
        IF NEW.subject_id IS NULL OR NEW.subject_id !~ '^[1-9][0-9]{0,9}$' THEN
            RAISE EXCEPTION 'A valid location subject is required';
        END IF;
        IF NEW.subject_type='SHOP' THEN
            IF NOT EXISTS(SELECT 1 FROM public.shops s JOIN public.sellers v ON v.id=s.seller_id
                          WHERE s.id=NEW.subject_id::bigint AND v.user_id=NEW.target_user_id)
            THEN RAISE EXCEPTION 'Location owner mismatch'; END IF;
        ELSIF NEW.subject_type='CUSTOMER_ADDRESS' THEN
            IF NOT EXISTS(SELECT 1 FROM public.customer_addresses a WHERE a.id=NEW.subject_id::bigint
                          AND a.customer_id=NEW.target_user_id)
            THEN RAISE EXCEPTION 'Location owner mismatch'; END IF;
        ELSE RAISE EXCEPTION 'Invalid location subject'; END IF;
    END IF;
    IF NEW.target_user_id IS NOT NULL AND NOT EXISTS(
        SELECT 1 FROM public.users WHERE id=NEW.target_user_id AND role IN ('CUSTOMER','SELLER','DRIVER')
    ) THEN RAISE EXCEPTION 'Admin/role mutation is forbidden'; END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_admin_operation_audit ON public.admin_operation_audits;
CREATE TRIGGER protect_admin_operation_audit BEFORE INSERT OR UPDATE OR DELETE ON public.admin_operation_audits
FOR EACH ROW EXECUTE FUNCTION public.protect_admin_operation_audit();

CREATE OR REPLACE FUNCTION public.protect_operation_notification() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog, public AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Notification history cannot be deleted'; END IF;
    IF TG_OP='INSERT' THEN
        IF NOT EXISTS(SELECT 1 FROM public.admin_operation_audits WHERE id=NEW.audit_id AND action='NOTIFY')
           OR NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.recipient_id AND role IN ('CUSTOMER','SELLER','DRIVER'))
        THEN RAISE EXCEPTION 'Invalid notification audience or audit'; END IF;
    ELSE
        IF ROW(NEW.id,NEW.audit_id,NEW.recipient_id,NEW.title,NEW.body,NEW.created_at)
              IS DISTINCT FROM ROW(OLD.id,OLD.audit_id,OLD.recipient_id,OLD.title,OLD.body,OLD.created_at)
           OR OLD.read_at IS NOT NULL OR NEW.read_at IS NULL
        THEN RAISE EXCEPTION 'Only the first read timestamp may be recorded'; END IF;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS protect_operation_notification ON public.operation_notifications;
CREATE TRIGGER protect_operation_notification BEFORE INSERT OR UPDATE OR DELETE ON public.operation_notifications
FOR EACH ROW EXECUTE FUNCTION public.protect_operation_notification();

REVOKE ALL ON public.admin_operation_audits, public.operation_notifications FROM PUBLIC;
REVOKE ALL ON public.admin_operation_audits, public.operation_notifications FROM flower_commercial_api;
GRANT SELECT, INSERT ON public.admin_operation_audits TO flower_commercial_api;
GRANT SELECT, INSERT ON public.operation_notifications TO flower_commercial_api;
GRANT UPDATE(read_at) ON public.operation_notifications TO flower_commercial_api;
GRANT USAGE, SELECT ON SEQUENCE public.admin_operation_audits_id_seq, public.operation_notifications_id_seq TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_admin_operation_audit(), public.protect_operation_notification() FROM PUBLIC;
COMMIT;
