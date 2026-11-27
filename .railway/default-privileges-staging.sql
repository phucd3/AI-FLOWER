\set ON_ERROR_STOP on
BEGIN;

DO $$
BEGIN
    IF current_database() <> 'ai_flower_staging' OR current_user <> 'flower_staging_migrator'
        OR session_user <> 'flower_staging_migrator' THEN
        RAISE EXCEPTION 'Default privileges require the staging database and migration role';
    END IF;
END $$;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO flower_staging_api;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO flower_staging_api;

COMMIT;
