\set ON_ERROR_STOP on
BEGIN;

DO $$
BEGIN
    IF current_database() <> 'ai_flower_staging' OR current_user <> 'flower_staging_admin' THEN
        RAISE EXCEPTION 'Bootstrap requires the isolated staging database and administrator';
    END IF;
END $$;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE ROLE flower_staging_migrator LOGIN;
CREATE ROLE flower_staging_api LOGIN;
REVOKE CONNECT ON DATABASE ai_flower_staging FROM PUBLIC;
GRANT CONNECT ON DATABASE ai_flower_staging TO flower_staging_migrator, flower_staging_api;
GRANT USAGE, CREATE ON SCHEMA public TO flower_staging_migrator;
GRANT USAGE ON SCHEMA public TO flower_staging_api;
ALTER DEFAULT PRIVILEGES FOR ROLE flower_staging_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO flower_staging_api;
ALTER DEFAULT PRIVILEGES FOR ROLE flower_staging_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO flower_staging_api;

COMMIT;
