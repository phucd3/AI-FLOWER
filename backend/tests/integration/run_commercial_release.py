"""Disposable PostgreSQL and Caddy browser integration; providers are stubbed."""

import json
import hashlib
import argparse
from base64 import urlsafe_b64encode
import os
import re
from pathlib import Path
import secrets
import string
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from browser_transport_readiness import wait_browser_transport


ROOT = Path(__file__).resolve().parents[3]
MIGRATION_DIR = ROOT / "backend/migrations"
P2_MANIFEST = json.loads((MIGRATION_DIR / "commercial_p2_manifest.json").read_text(encoding="utf-8"))
PG_IMAGE = "pgvector/pgvector:0.8.7-pg16-trixie"
OPERATIONAL_PG_IMAGE = "pgvector/pgvector@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
ORIGIN = "https://pilot.flower.test"
DB = "ai_flower_commercial"
MEMBERS = ("CUSTOMER", "SELLER", "DRIVER", "ADMIN")


def run_provider_location_migration_probe(docker, psql, migration_path, rollback_path):
    """Exercise migration on disposable PG data, including weak-check recovery."""
    database = f"ai_flower_location_probe_{uuid4().hex[:10]}"

    def sql(statement, *, check=True):
        return docker(*psql, "-d", database, data=statement.encode(), check=check)

    try:
        docker(*psql, "-d", "postgres", data=f"CREATE DATABASE {database};".encode())
        sql("""
            CREATE TABLE users (id integer PRIMARY KEY);
            INSERT INTO users VALUES (1);
            CREATE TABLE routing_location_approvals (
                kind varchar(20) NOT NULL,
                subject_id integer NOT NULL,
                fingerprint varchar(64) NOT NULL,
                revision varchar(32) NOT NULL,
                approved_by integer NOT NULL REFERENCES users(id),
                evidence_reference varchar(255) NOT NULL,
                approved_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (kind, subject_id)
            );
            INSERT INTO routing_location_approvals
                (kind, subject_id, fingerprint, revision, approved_by, evidence_reference)
            VALUES ('customer-address', 1, repeat('a', 64), repeat('b', 32), 1, 'existing-admin-approval');
        """)
        migration = migration_path.read_bytes()
        assert docker(*psql, "-d", database, data=migration).returncode == 0
        assert sql("SELECT count(*) FROM routing_location_approvals WHERE verification_source='ADMIN' AND approved_by=1 AND provider_evidence_hash IS NULL;").stdout.strip() == b"1"
        assert docker(*psql, "-d", database, data=migration).returncode == 0, "migration is not idempotent"

        prefix = "INSERT INTO routing_location_approvals (kind,subject_id,fingerprint,revision,approved_by,evidence_reference,verification_source,provider_evidence_hash) VALUES"
        invalid = (
            prefix + " ('customer-address',2,repeat('a',64),repeat('b',32),NULL,'test','VIETMAP_PLACE_V4',NULL);",
            prefix + " ('customer-address',3,repeat('a',64),repeat('b',32),NULL,'test','VIETMAP_PLACE_V4','bad');",
            prefix + " ('customer-address',4,repeat('a',64),repeat('b',32),NULL,'test','NOT_A_PROVIDER',repeat('b',64));",
            prefix + " ('customer-address',5,repeat('a',64),repeat('b',32),NULL,'test','ADMIN',NULL);",
            prefix + " ('customer-address',6,repeat('a',64),repeat('b',32),1,'test','ADMIN',repeat('b',64));",
        )
        for statement in invalid:
            assert sql(statement, check=False).returncode != 0, "invalid source/hash/Admin row passed the CHECK"

        # The old Backend's Admin review updates approved_by but does not know the
        # new audit columns; its write must stay valid during application rollback.
        sql(prefix + " ('customer-address',7,repeat('a',64),repeat('b',32),NULL,'test','VIETMAP_PLACE_V4',repeat('b',64));")
        sql("UPDATE routing_location_approvals SET approved_by=1 WHERE kind='customer-address' AND subject_id=7;")
        sql("UPDATE routing_location_approvals SET verification_source='ADMIN', provider_evidence_hash=NULL, evidence_reference='manual-admin-review' WHERE kind='customer-address' AND subject_id=7;")
        assert sql("SELECT verification_source || ':' || (approved_by IS NOT NULL)::text FROM routing_location_approvals WHERE subject_id=7;").stdout.strip() == b"ADMIN:true"

        # Recreate the previous weak CHECK and corrupt legacy data. The tightened
        # migration must fail transactionally instead of accepting NULL evidence.
        sql("""
            ALTER TABLE routing_location_approvals DROP CONSTRAINT ck_routing_location_verification_evidence;
            ALTER TABLE routing_location_approvals ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
                (verification_source='ADMIN' AND approved_by IS NOT NULL AND provider_evidence_hash IS NULL)
                OR (verification_source IN ('VIETMAP_PLACE_V4','VIETMAP_REVERSE_V4')
                    AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
            );
            INSERT INTO routing_location_approvals
                (kind, subject_id, fingerprint, revision, approved_by, evidence_reference,
                 verification_source, provider_evidence_hash)
            VALUES ('customer-address',8,repeat('a',64),repeat('b',32),NULL,'legacy-bad',
                    'VIETMAP_REVERSE_V4',NULL);
        """)
        failed_upgrade = docker(*psql, "-d", database, data=migration, check=False)
        assert failed_upgrade.returncode != 0, "migration accepted pre-existing NULL provider evidence"
        assert sql("SELECT count(*) FROM routing_location_approvals WHERE subject_id=8 AND provider_evidence_hash IS NULL;").stdout.strip() == b"1"
        definition = sql("""
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conname='ck_routing_location_verification_evidence'
              AND conrelid='public.routing_location_approvals'::regclass;
        """)
        assert b"provider_evidence_hash IS NOT NULL" not in definition.stdout, "failed upgrade partially changed the schema"
        assert sql("SELECT to_regclass('public.routing_location_proof_uses') IS NOT NULL;").stdout.strip() == b"t"
        sql("DELETE FROM routing_location_approvals WHERE subject_id=8;")
        sql("""
            ALTER TABLE routing_location_approvals DROP CONSTRAINT ck_routing_location_verification_evidence;
            ALTER TABLE routing_location_approvals ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
                (verification_source='ADMIN' AND approved_by IS NOT NULL AND provider_evidence_hash IS NULL)
                OR (verification_source IN ('VIETMAP_PLACE_V4','VIETMAP_REVERSE_V4')
                    AND provider_evidence_hash IS NOT NULL AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
            ) NOT VALID;
        """)
        assert sql("SELECT NOT convalidated FROM pg_constraint WHERE conname='ck_routing_location_verification_evidence';").stdout.strip() == b"t"
        assert docker(*psql, "-d", database, data=migration).returncode == 0
        assert sql("SELECT convalidated FROM pg_constraint WHERE conname='ck_routing_location_verification_evidence';").stdout.strip() == b"t"
        print("PASS PG16 migration validates an existing strict NOT VALID CHECK", flush=True)
        sql(prefix + " ('customer-address',9,repeat('a',64),repeat('b',32),NULL,'provider-audit','VIETMAP_PLACE_V4',repeat('c',64));")
        blocked_rollback = docker(*psql, "-d", database, data=rollback_path.read_bytes(), check=False)
        assert blocked_rollback.returncode != 0, "rollback discarded provider-verification evidence"
        assert sql("SELECT to_regclass('public.routing_location_proof_uses') IS NOT NULL;").stdout.strip() == b"t"
        sql("DELETE FROM routing_location_approvals WHERE subject_id BETWEEN 2 AND 9;")
        assert docker(*psql, "-d", database, data=rollback_path.read_bytes()).returncode == 0
        assert sql("SELECT to_regclass('public.routing_location_proof_uses') IS NULL;").stdout.strip() == b"t"
        assert sql("SELECT count(*) FROM pg_attribute WHERE attrelid='public.routing_location_approvals'::regclass AND attname IN ('verification_source','provider_evidence_hash') AND NOT attisdropped;").stdout.strip() == b"0"
        assert sql("SELECT attnotnull FROM pg_attribute WHERE attrelid='public.routing_location_approvals'::regclass AND attname='approved_by' AND NOT attisdropped;").stdout.strip() == b"t"
        print("PASS PG16 rollback refuses provider audit loss, then safely restores the pre-migration schema after test rows are removed", flush=True)
        print("PASS PG16 migration: pre-existing Admin approval, strict hash/source/Admin cases, old-Backend review compatibility, idempotency and fail-closed weak-check upgrade", flush=True)
    finally:
        docker(*psql, "-d", "postgres", data=f"DROP DATABASE IF EXISTS {database} WITH (FORCE);".encode(), check=False)


def main(reuse_staging=False, costing_only=False, rehearsal=False, wallet_rehearsal=False, operational_only=False, cod_only=False, voucher_evidence=None, auth_evidence=None):
    cod_only = cod_only or bool(auth_evidence)
    operational_only = operational_only or cod_only
    pg_image = OPERATIONAL_PG_IMAGE if operational_only or voucher_evidence else PG_IMAGE
    if os.name == 'nt':
        # Fixture proof labels contain Vietnamese and arrows. Redirection on a
        # clean Windows console must not fail after a successful database check.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, 'reconfigure'):
                stream.reconfigure(encoding='utf-8')
    suffix = uuid4().hex[:10]
    network, edge, pg, api, web, media = [f"flower-pilot-{suffix}-{name}" for name in ("test", "edge", "db", "api", "web", "media")]
    migrator, runtime = (secrets.token_hex(24) for _ in range(2))
    passwords = {role: secrets.token_hex(16) for role in MEMBERS}
    passwords["ADMIN"] = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(48))
    api_image = os.getenv("COMMERCIAL_TEST_API_IMAGE", "ai-flower-commercial-api:blockers")
    rollback_image = os.getenv("COMMERCIAL_TEST_ROLLBACK_API_IMAGE")
    baseline_image = os.getenv("COMMERCIAL_TEST_HISTORY_API_IMAGE")
    if rehearsal and (not reuse_staging or not baseline_image):
        raise SystemExit("Rehearsal needs --reuse-staging and the a523128 fixture Backend image")
    web_image = os.getenv("COMMERCIAL_TEST_WEB_IMAGE", "ai-flower-commercial-web:blockers")

    catalog_baseline = os.getenv("COMMERCIAL_TEST_CATALOG_BASELINE_IMAGE")

    def docker(*args, values=None, data=None, check=True):
        result = subprocess.run(["docker", *args], input=data, capture_output=True,
                                env={**os.environ, **(values or {})}, timeout=90)
        if check and result.returncode:
            # Keep configuration and provider inputs out of diagnostics.
            if not values:
                raise RuntimeError(result.stderr.decode(errors="replace").strip() or f"Docker {args[0]} failed")
            raise RuntimeError(f"Docker {args[0]} failed")
        return result

    def terms_environment(image, values):
        if image in {baseline_image, rollback_image, catalog_baseline} and "COMMERCIAL_TERMS_VERSION" in values:
            return {**values, "COMMERCIAL_TERMS_VERSION": "public-registration-2026-11-v1"}
        return values

    def container(name, image, *command, values=None, flags=(), network_name=network, check=True, data=None):
        values = terms_environment(image, values or {})
        environment = [flag for key in values for flag in ("--env", key)]
        return docker("run", "--rm", "--pull", "never", "--network", network_name, "--name", name,
                      *environment, *flags, image, *command, values=values, check=check, data=data)

    host = "pgvector.railway.internal" if reuse_staging else "db.railway.internal"
    mount_path = "/srv/ai-flower-media" if reuse_staging else "/srv/ai-flower-commercial-media"
    media_path = f"{mount_path}/delivery_photos/commercial-live" if reuse_staging else mount_path
    env = {
        "APP_ENV": "commercial_live", "COMMERCIAL_DATA_MODE": "TEST", "RAILWAY_ENVIRONMENT_NAME": "commercial-live",
        "COMMERCIAL_FINANCE_APPROVAL_MODE": "SINGLE_ADMIN",
        "DATABASE_URL": f"postgresql://flower_commercial_api:{runtime}@{host}/{DB}",
        "CORS_FRONTEND_ORIGINS": ORIGIN, "JWT_EXPIRE_MINUTES": "30",
        "MEDIA_ROOT": media_path, "RAILWAY_VOLUME_MOUNT_PATH": mount_path,
        "PUBLIC_REGISTRATION_ENABLED": "true", "COMMERCIAL_PUBLIC_EMAIL_SIGNUP_ENABLED": "true",
        "EMAIL_PROVIDER": "resend", "EMAIL_FROM": "qa@example.org",
        "RESEND_API_KEY": "fixture-only", "SOCIAL_GOOGLE_ENABLED": "true", "SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED": "true",
        "SOCIAL_GOOGLE_CLIENT_ID": "fixture.apps.googleusercontent.com", "SOCIAL_GOOGLE_CLIENT_SECRET": "fixture-only",
        "SOCIAL_GOOGLE_REDIRECT_ORIGIN": ORIGIN, "COMMERCIAL_TERMS_VERSION": "public-registration-2026-12-v2",
        "COMMERCIAL_TERMS_URL": ORIGIN + "/terms",
        **{f"FIXTURE_{role}_PASSWORD": password for role, password in passwords.items()},
    }
    for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET", "COMMERCIAL_PROXY_SECRET"):
        env[key] = secrets.token_hex(24)
    for scope in ("PROJECT", "ENVIRONMENT"):
        env[f"RAILWAY_{scope}_ID"] = env[f"FLOWER_COMMERCIAL_{scope}_ID"] = str(uuid4())
    jobs = {**env, "RAILWAY_SERVICE_NAME": "flower-commercial-migration",
            "COMMERCIAL_MIGRATION_DATABASE_URL": f"postgresql://flower_commercial_migrator:{migrator}@{host}/{DB}"}
    if reuse_staging:
        env.update(RAILWAY_ENVIRONMENT_NAME="staging", COMMERCIAL_RAILWAY_REUSE_STAGING="true",
                   RAILWAY_SERVICE_NAME="AI-FLOWER")
        env["RAILWAY_SERVICE_ID"] = env["FLOWER_COMMERCIAL_BACKEND_SERVICE_ID"] = str(uuid4())
        jobs.update(RAILWAY_ENVIRONMENT_NAME="staging", COMMERCIAL_RAILWAY_REUSE_STAGING="true",
                    RAILWAY_SERVICE_NAME="flower-staging-migration")
        jobs["RAILWAY_SERVICE_ID"] = jobs["FLOWER_COMMERCIAL_MIGRATION_SERVICE_ID"] = str(uuid4())
    env.update(COMMERCIAL_CHECKOUT_ENABLED="true", COMMERCIAL_PILOT_CUSTOMER_IDS="[5]",
               COMMERCIAL_PILOT_TOTAL_VND="1000000", COMMERCIAL_PILOT_CUSTOMER_DAILY_VND="500000",
               PAYOS_ENABLED="true", PAYOS_RECONCILIATION_ENABLED="true", PAYOS_PILOT_CUSTOMER_IDS="[5]",
               PAYOS_CLIENT_ID="fixture-only", PAYOS_API_KEY="fixture-only", PAYOS_CHECKSUM_KEY="fixture-payos-only",
               PAYOS_FRONTEND_ORIGIN=ORIGIN, COMMERCIAL_PAYOS_MAX_ORDER_VND="500000",
               COMMERCIAL_PAYOS_WALLET_FUNDING_ENABLED="true",
               COMMERCIAL_PAYOS_SELLER_FUNDING_ENABLED="true", SELLER_FINANCE_ENABLED="true",
               SELLER_BANK_ENCRYPTION_KEY=urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
               FINANCIAL_ADMIN_USER_IDS="[4]",
               DELIVERY_CALENDAR_ENABLED="true", ROAD_DISTANCE_PROVIDER="vietmap", VIETMAP_API_KEY="fixture-only",
               VIETMAP_ADDRESS_API_KEY="fixture-only")
    if voucher_evidence:
        # Two successful synthetic orders total 580000 VND. Keep the exposure
        # check active while sizing this fixture's cap for its two orders.
        env.update(COMMERCIAL_PILOT_CUSTOMER_IDS="[1]", COMMERCIAL_PILOT_CUSTOMER_DAILY_VND="700000", PAYOS_ENABLED="false",
                   PAYOS_RECONCILIATION_ENABLED="false", COMMERCIAL_PAYOS_WALLET_FUNDING_ENABLED="false",
                   COMMERCIAL_PAYOS_SELLER_FUNDING_ENABLED="false")
    fixture_dir = ROOT / "backend/tests/integration"
    fixture = ("--mount", f"type=bind,source={fixture_dir},target=/fixtures,readonly")
    fixture += ("--mount", f"type=bind,source={ROOT / 'frontend/e2e/fixture-commercial-product.webm'},target=/fixture-product.webm,readonly")
    media_mount = ("--mount", f"type=volume,source={media},target={mount_path}")
    clone, clone_media = f"{pg}-restored", f"{media}-restored"

    docker("network", "create", "--internal", network)
    try:
        docker("network", "create", edge)
        docker("volume", "create", media)
        container(pg, pg_image, flags=(
            "-d", "--network-alias", host, "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid",
        ), values={"POSTGRES_PASSWORD": secrets.token_hex(24)})
        for _ in range(40):
            if not docker("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode:
                break
            time.sleep(.5)
        else:
            raise RuntimeError("Fixture PostgreSQL did not start")
        psql = ("exec", "-i", pg, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres")
        docker(*psql, data=(f"CREATE ROLE flower_commercial_migrator LOGIN PASSWORD '{migrator}';\n"
                           f"CREATE ROLE flower_commercial_api LOGIN PASSWORD '{runtime}';\n"
                           f"CREATE DATABASE {DB} OWNER flower_commercial_migrator;\n").encode())
        docker(*psql, "-d", DB, data=b"CREATE EXTENSION vector;")
        run_provider_location_migration_probe(
            docker, psql, ROOT / "backend/migrations/20261129_provider_location_verification.up.sql",
            ROOT / "backend/migrations/20261129_provider_location_verification.down.sql")
        if reuse_staging:
            staging_password = secrets.token_hex(24)
            docker(*psql, data=f"""
                CREATE ROLE flower_staging_api LOGIN PASSWORD '{staging_password}';
                CREATE ROLE flower_staging_migrator NOLOGIN;
                CREATE DATABASE ai_flower_staging OWNER flower_staging_migrator;
                REVOKE CONNECT, TEMPORARY ON DATABASE ai_flower_staging FROM PUBLIC;
                GRANT CONNECT ON DATABASE ai_flower_staging TO flower_staging_api, flower_staging_migrator;
            """.encode())
            blocked = container(f"{pg}-open-acl", api_image, "python", "-m", "app.railway_commercial", "preflight",
                                values=jobs, check=False)
            assert blocked.returncode and b"denied CONNECT" in blocked.stderr
            docker(*psql, data=f"REVOKE ALL ON DATABASE {DB} FROM PUBLIC; GRANT CONNECT ON DATABASE {DB} TO flower_commercial_api;".encode())
            denied = docker("exec", "-e", "PGPASSWORD", pg, "psql", "-h", "127.0.0.1", "-d", "ai_flower_staging",
                            "-U", "flower_commercial_api", "-c", "SELECT 1",
                            values={"PGPASSWORD": runtime}, check=False)
            assert denied.returncode and b"CONNECT privilege" in denied.stderr
            denied = docker("exec", "-e", "PGPASSWORD", pg, "psql", "-h", "127.0.0.1", "-d", DB,
                            "-U", "flower_staging_api", "-c", "SELECT 1",
                            values={"PGPASSWORD": staging_password}, check=False)
            assert denied.returncode and b"CONNECT privilege" in denied.stderr
            # Initialize only this newly-created disposable volume. Runtime
            # containers retain the image's non-root user; restored/LIVE media
            # must never receive an automatic ownership rewrite.
            container(f"{api}-media-init", pg_image, "sh", "-ec",
                      f"test ! -e {mount_path}/old.txt; mkdir -p {media_path}; "
                      f"printf old > {mount_path}/old.txt; "
                      f"chown 10001:10001 {media_path}; chmod 0750 {media_path}",
                      flags=media_mount, network_name="none")
            container(f"{api}-media", api_image, "sh", "-ec",
                      f"test -w {media_path}; test -r {mount_path}/old.txt", flags=media_mount)
            print("PASS PostgreSQL rejects cross-database access and commercial preflight rejects unsafe ACLs", flush=True)
        preflight = container(f"{pg}-preflight", api_image, "python", "-m", "app.railway_commercial", "preflight", values=jobs)
        assert b"Commercial migration preflight verified" in preflight.stdout
        assert docker(*psql, "-d", DB, data=b"SELECT count(*) FROM pg_tables WHERE schemaname='public';").stdout.strip() == b"0"
        if rehearsal:
            from commercial_checkpoint_rehearsal import rehearse
            rehearse(docker, container, psql, pg, clone, network, host, mount_path, media_mount, clone_media,
                     fixture, env, jobs, migrator, runtime, passwords["ADMIN"], baseline_image, api_image,
                     wallet_rehearsal=wallet_rehearsal)
            return
        if rollback_image:
            old_bootstrap = container(f"{pg}-rollback-baseline", rollback_image, "python", "-m",
                                      "app.railway_commercial", "bootstrap", values=jobs)
            assert b"Commercial bootstrap verified" in old_bootstrap.stdout
            assert docker(*psql, "-d", DB, data=b"SELECT to_regclass('public.routing_location_proof_uses') IS NULL;").stdout.strip() == b"t"
        for i in range(2):
            job = container(f"{pg}-job-{i}", api_image, "python", "-m", "app.railway_commercial", values=jobs)
            assert b"Commercial bootstrap verified" in job.stdout
        assert docker(*psql, "-d", DB, data=b"SELECT data_mode FROM commercial_provenance;").stdout.strip() == b"TEST"
        relabel = container(f"{pg}-relabel", api_image, "python", "-m", "app.railway_commercial",
                            values={**jobs, "COMMERCIAL_DATA_MODE": "LIVE", "PUBLIC_REGISTRATION_ENABLED": "false",
                                    "SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED": "false"}, check=False)
        assert relabel.returncode and b"cannot be relabeled" in relabel.stderr
        print("PASS PostgreSQL 16 commercial migrations twice and TEST provenance", flush=True)
        p2 = P2_MANIFEST["steps"]
        for direction, order in (("up", p2), ("down", reversed(p2)), ("up", p2)):
            for migration in order:
                sql = (ROOT / f"backend/migrations/{migration}.{direction}.sql").read_bytes()
                docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + sql)
        print("PASS P2 up/down/up before operational data", flush=True)
        container(f"{api}-fixtures", api_image, "python", "-c", 'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["seed"]()',
                  values=env, flags=fixture + media_mount)
        admin = {**jobs, "COMMERCIAL_INITIAL_ADMIN_EMAIL": "admin@example.org", "COMMERCIAL_INITIAL_ADMIN_PASSWORD": passwords["ADMIN"]}
        args = ("python", "-m", "app.railway_commercial", "provision-first-admin")
        assert b"Commercial Admin provisioned" in container(f"{api}-admin", api_image, *args, values=admin).stdout
        repeated_admin = container(f"{api}-admin-repeat", api_image, *args, values=admin, check=False)
        assert repeated_admin.returncode and b"already provisioned" in repeated_admin.stderr
        location_smoke = container(f"{api}-location-migration-smoke", api_image, "python", "-c",
                                   'import runpy; runpy.run_path("/fixtures/provider_location_migration_smoke.py")["run"]()',
                                   values={**env, "AI_FLOWER_DISPOSABLE_PG_PROBE": "true"}, flags=fixture)
        assert b"PASS PostgreSQL 16 evidence/hash/source checks" in location_smoke.stdout
        if reuse_staging:
            schema = ("python", "-m", "app.railway_commercial", "check-schema")
            check = container(f"{api}-schema", api_image, *schema, values=env)
            assert b"Commercial runtime schema verified" in check.stdout
            if rollback_image:
                old_schema = container(f"{api}-rollback-schema", rollback_image, *schema, values=env)
                assert b"Commercial runtime schema verified" in old_schema.stdout
                print("PASS previous Backend check-schema against the upgraded PostgreSQL schema", flush=True)
            denied = container(f"{api}-schema-credentials", api_image, *schema,
                               values={**env, "COMMERCIAL_MIGRATION_DATABASE_URL": "not-a-dsn"}, check=False)
            assert denied.returncode and b"must not receive" in denied.stderr
            denied = container(f"{api}-legacy-credentials", api_image, *schema,
                               values={**env, "STAGING_MIGRATION_DATABASE_URL": "not-a-dsn"}, check=False)
            assert denied.returncode and b"legacy staging migration credential" in denied.stderr
            print("PASS commercial pre-deploy validates PostgreSQL without the volume or migration credentials", flush=True)
        if operational_only:
            if cod_only:
                # Fixture-only sequence reservation through the disposable DBA,
                # never widening the application role's sequence privileges.
                docker(*psql, "-d", DB, data=b"DO $$ BEGIN IF EXISTS(SELECT FROM orders) THEN RAISE EXCEPTION 'Refuse fixture reseed'; END IF; END $$; SELECT setval(pg_get_serial_sequence('orders','id'),3,true); SELECT setval(pg_get_serial_sequence('seller_orders','id'),3,true); SELECT setval(pg_get_serial_sequence('deliveries','id'),3,true); SELECT setval(pg_get_serial_sequence('delivery_jobs','id'),3,true);")
            seed_name = 'cod_launch_fixture' if cod_only else 'operational_launch_fixture'
            seeded = container(f"{api}-operational-fixture", api_image, "python", "-c",
                      f'import runpy; runpy.run_path("/fixtures/{seed_name}.py")["seed"]()',
                      values=env, flags=(*fixture, *media_mount), check=False)
            if seeded.returncode:
                failures = [line for line in seeded.stderr.decode(errors="replace").splitlines()
                            if re.match(r"^(?:TypeError|ValueError|NameError|AttributeError|RuntimeError|AssertionError|sqlalchemy\.exc\.[A-Za-z]+|psycopg\.errors\.[A-Za-z]+):", line)]
                raise RuntimeError("Disposable COD fixture failed: " + " | ".join(failures)[:600])
            cod_baseline = json.loads(seeded.stdout.decode().splitlines()[-1]) if cod_only else None
            env.update(COMMERCIAL_OPERATIONAL_GUARD_ENABLED="true", COMMERCIAL_DEMO_READ_ONLY="false",
                       COMMERCIAL_CHECKOUT_ENABLED="false", COMMERCIAL_PUBLIC_CHECKOUT_ENABLED="false",
                       PAYOS_ENABLED="false", PAYOS_RECONCILIATION_ENABLED="false", PAYOS_PAYOUT_ENABLED="false",
                       COMMERCIAL_PUBLIC_PAYOS_ENABLED="false", COMMERCIAL_PAYOS_WALLET_FUNDING_ENABLED="false",
                       COMMERCIAL_PAYOS_SELLER_FUNDING_ENABLED="false", FINANCIAL_RECONCILIATION_ENABLED="true")

        if cod_only:
            env.update(COMMERCIAL_COD_CHECKOUT_ENABLED="true", COMMERCIAL_CHECKOUT_ENABLED="true",
                       COMMERCIAL_PUBLIC_CHECKOUT_ENABLED="true", COMMERCIAL_OWNER_PILOT_ONLY="false",
                       COMMERCIAL_COD_NEW_ORDERS_FROM=cod_baseline['start'],
                       COMMERCIAL_COD_AFTER_ORDER_ID=str(cod_baseline['floor']))

        def prove_p2():
            costing = container(f"{api}-single-admin-costing", api_image, "python", "/fixtures/single_admin_costing_smoke.py",
                                values={**env, "PYTHONPATH":"/app"}, flags=fixture + media_mount, check=False)
            if costing.returncode:
                errors = costing.stderr.decode(errors="replace").splitlines()
                safe = [line for line in errors if line.startswith(("AssertionError", "AttributeError", "TypeError", "HTTPException"))
                        or 'File "/fixtures/single_admin_costing_smoke.py"' in line or line.startswith("sqlalchemy.exc.")]
                raise RuntimeError("P2 PostgreSQL probe failed: " + "; ".join(safe))
            print(costing.stdout.decode().strip(), flush=True)
            denied = docker(*psql, "-d", DB, data=(
                b"SET ROLE flower_commercial_api; UPDATE cod_failed_advance_events SET details='{}' WHERE id=-1;"
            ), check=False)
            assert denied.returncode and b"permission denied" in denied.stderr
            rollback = (ROOT / "backend/migrations/20261130_inventory_verified_issue.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + rollback, check=False)
            assert guarded.returncode and b"Cannot remove inventory issue" in guarded.stderr
            campaign_rollback = (ROOT / "backend/migrations/20261202_crm_campaign_pause.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + campaign_rollback, check=False)
            assert guarded.returncode and b"crm_campaigns_check" in guarded.stderr
            policy_rollback = (ROOT / "backend/migrations/20261202_crm_policy_history.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + policy_rollback, check=False)
            assert guarded.returncode and b"crm_policy_versions_check" in guarded.stderr
            money_rollback = (ROOT / "backend/migrations/20261203_commercial_whole_vnd.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + money_rollback, check=False)
            assert guarded.returncode and b"Cannot remove Commercial money policy history" in guarded.stderr
            voucher_rollback = (ROOT / "backend/migrations/20261203_commercial_voucher_terms.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + voucher_rollback, check=False)
            assert guarded.returncode and b"Cannot remove Commercial voucher funding" in guarded.stderr
            loyalty_rollback = (ROOT / "backend/migrations/20261204_commercial_loyalty_lots.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + loyalty_rollback, check=False)
            assert guarded.returncode and b"Cannot remove Commercial loyalty ledger history" in guarded.stderr
            funding_rollback = (ROOT / "backend/migrations/20261204_commercial_voucher_funding.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + funding_rollback, check=False)
            assert guarded.returncode and b"Cannot remove Commercial voucher funding history" in guarded.stderr
            rollback = (ROOT / "backend/migrations/20261205_commercial_loyalty_refunds.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + rollback, check=False)
            assert guarded.returncode and b"Cannot remove Commercial loyalty refund history" in guarded.stderr
            rollback = (ROOT / "backend/migrations/20261205_commercial_voucher_approvals.down.sql").read_bytes()
            guarded = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + rollback, check=False)
            assert guarded.returncode and b"Cannot remove approved voucher funding history" in guarded.stderr
            print("PASS P2 append-only ACL and rollback refusal with history", flush=True)

        if costing_only:
            prove_p2()
            return
        if env["COMMERCIAL_CHECKOUT_ENABLED"] == "true":
            # Seed historical orders before enabling the guard for newly placed orders.
            minimum_payable = (MIGRATION_DIR / "20261217_z_minimum_order_payable.up.sql").read_bytes()
            docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_migrator;\n" + minimum_payable)
            print("PASS PostgreSQL 16 minimum payable policy installed for checkout", flush=True)
        command = ('import runpy, uvicorn; runpy.run_path("/fixtures/commercial_release_fixture.py")["install"](); '
                   'uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=False, access_log=False)')
        def start_api(image=api_image, *, demo=False):
            values = {**env, "COMMERCIAL_DEMO_READ_ONLY": "true"} if demo else env
            container(api, image, "python", "-c", command, values=values,
                      flags=("-d", "--network-alias", "api", *media_mount, *fixture))
            for _ in range(35):
                probe = docker("exec", api, "python", "-c", "from urllib.request import urlopen,Request; "
                               "print(urlopen(Request('http://127.0.0.1:8000/ready',headers={'Host':'healthcheck.railway.app'}),timeout=1).status)", check=False)
                if not probe.returncode and probe.stdout.strip() == b"200":
                    return
                time.sleep(.5)
            logs = docker("logs", api, check=False)
            raise RuntimeError((logs.stderr + logs.stdout).decode(errors="replace")[-3000:])

        verify_demo = not operational_only and not voucher_evidence and os.getenv("FINAL_RC_DEMO_READ_ONLY") == "1"
        start_api(demo=verify_demo)
        print("PASS production-shape commercial startup with private role, provenance and media mount", flush=True)

        with tempfile.TemporaryDirectory(prefix="flower-commercial-caddy-") as tmp:
            caddy = Path(tmp) / "Caddyfile"
            cfg = (ROOT / "frontend/Caddyfile").read_text().replace("auto_https off", "auto_https disable_redirects", 1)
            # Chromium remaps the synthetic HTTPS host to Docker's ephemeral
            # loopback port. Use one transport for the probe and the browser.
            cfg = cfg.replace("servers {", "servers {\n\t\tprotocols h1", 1)
            # The isolated TLS fixture exposes only443 on host loopback. Preserve
            # the image's HTTP liveness contract on an unpublished listener;
            # all other paths there remain unavailable rather than bypass ingress.
            cfg += '\nhttp://:8080 {\n handle /frontend-health {\n respond "ok" 200\n }\n respond "TEST maintenance" 503\n}\n'
            caddy.write_text(cfg.replace("http://:{$PORT:8080} {", f"{ORIGIN}:443 {{\n\ttls internal", 1), encoding="utf-8")
            container(web, web_image, values={"BACKEND_UPSTREAM": "http://api:8000", "COMMERCIAL_PROXY_SECRET": env["COMMERCIAL_PROXY_SECRET"]},
                      flags=("-d", "-p", "127.0.0.1::443", "--mount", f"type=bind,source={caddy},target=/etc/caddy/Caddyfile,readonly"),
                      network_name=edge)
            docker("network", "connect", network, web)
            port = docker("port", web, "443/tcp").stdout.decode().strip().rsplit(":", 1)[1]
            def wait_browser_edge(expected_demo):
                for _ in range(20):
                    probe = subprocess.run([
                        "curl", "--disable", "--proto", "=https", "--noproxy", "*", "--insecure", "--silent", "--fail", "--max-time", "2",
                        "--connect-to", f"pilot.flower.test:443:127.0.0.1:{port}",
                        f"{ORIGIN}/api/v1/storefront-mode",
                    ], capture_output=True, timeout=4)
                    if not probe.returncode and json.loads(probe.stdout).get("demo_read_only") is expected_demo:
                        wait_browser_transport(ORIGIN, port)
                        return
                    time.sleep(.25)
                raise RuntimeError("Disposable HTTPS edge did not return the expected storefront mode")

            wait_browser_edge(verify_demo)
            if auth_evidence:
                subprocess.run(["node", str(ROOT / "frontend/e2e/auth-readiness.mjs"), port,
                                os.getenv("BROWSER_EXECUTABLE", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                                str(auth_evidence)], input=json.dumps(passwords), text=True, check=True, timeout=360)
                print("PASS guarded TEST auth readiness: malformed providers/responses, four-role login/logout, settings and startup", flush=True)
                return
            if cod_only:
                subprocess.run(["node", str(ROOT / "frontend/e2e/cod-commercial-launch.mjs"), port,
                                os.getenv("BROWSER_EXECUTABLE", r"C:\Program Files\Google\Chrome\Application\chrome.exe")],
                               input=json.dumps(passwords), text=True, check=True, timeout=300)
                checked = docker("exec", api, "python", "-B", "-c",
                    'import json,runpy; print(json.dumps(runpy.run_path("/fixtures/cod_launch_fixture.py")["snapshot"]()))')
                cod_after = json.loads(checked.stdout.decode().splitlines()[-1])
                if cod_after != cod_baseline['history']:
                    raise RuntimeError('Protected synthetic history or positive wallet changed')
                schema_probe = docker(*psql, '-d', DB, data=b"SELECT to_regclass('public.payment_policy_rules') IS NULL AND to_regclass('public.w03_journal') IS NULL;")
                if schema_probe.stdout.strip() != b't' or len(P2_MANIFEST['steps']) != 14:
                    raise RuntimeError('Unexpected COD test schema topology')
                stock_check = docker('exec', api, 'python', '-B', '-c',
                    'import json,runpy; ns=runpy.run_path("/fixtures/cod_launch_fixture.py"); print(json.dumps(ns["verify_new_stock"]('+repr(cod_baseline['stock'])+','+repr(os.getenv('COD_BROWSER_FAILED_RETURN') == '1')+')))')
                cod_output = Path(os.environ['COD_BROWSER_EVIDENCE'])
                (cod_output / 'stock-readback.json').write_text(stock_check.stdout.decode().splitlines()[-1],encoding='utf-8')
                (cod_output / 'protected-history.json').write_text(json.dumps({
                    'status':'PASS','scope':'SYNTHETIC_TEST_ONLY','p2_topology_steps':len(P2_MANIFEST['steps']),'wallet_schema_present':False,
                    'before':cod_baseline['history'],'after':cod_after},indent=2),encoding='utf-8')
                print('PASS COD full-stack and protected historical snapshots unchanged',flush=True)
                return
            if operational_only:
                http = docker("exec", api, "python", "-B", "-c",
                              'import runpy; runpy.run_path("/fixtures/operational_inventory_rehearsal.py")')
                print(http.stdout.decode(), flush=True)
                subprocess.run(["node", str(ROOT / "frontend/e2e/operational-launch.mjs"), port,
                                os.getenv("BROWSER_EXECUTABLE", r"C:\Program Files\Google\Chrome\Application\chrome.exe")],
                               input=json.dumps(passwords), text=True, check=True, timeout=240)
                print("PASS operational guarded actual image: four-role HTTPS Browser and PostgreSQL", flush=True)
                return
            browser = os.getenv("BROWSER_EXECUTABLE", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            if voucher_evidence:
                subprocess.run(["node", str(ROOT / "frontend/e2e/voucher-commercial.mjs"), port, browser,
                                str(voucher_evidence)], input=json.dumps(passwords), text=True, check=True, timeout=240)
                allocations = docker(*psql, "-d", DB, data=b"""
                    SELECT jsonb_build_object(
                        'data_mode', (SELECT data_mode FROM commercial_provenance),
                        'rows', jsonb_agg(to_jsonb(receipt) ORDER BY receipt.code, receipt.sku)
                    ) FROM (
                        SELECT o.id AS order_id, v.code, pv.sku, i.line_total,
                               COALESCE(f.gross_vnd, i.line_total) AS gross_vnd, COALESCE(f.discount_vnd, 0) AS discount_vnd,
                               COALESCE(f.seller_vnd, 0) AS seller_vnd, COALESCE(f.platform_vnd, 0) AS platform_vnd,
                               p.amount AS payment_amount, p.method AS payment_method, p.status AS payment_status,
                               o.total_amount, o.delivery_fee, o.discount_amount, o.subtotal,
                               (SELECT count(*) FROM voucher_redemptions r WHERE r.order_id=o.id AND r.voucher_id=v.id) AS redemptions,
                               (SELECT count(*) FROM vouchers WHERE code='TEST-FOREIGN') AS forged
                        FROM orders o JOIN vouchers v ON v.code=o.voucher_code
                        JOIN order_items i ON i.order_id=o.id JOIN product_variants pv ON pv.id=i.variant_id
                        JOIN payments p ON p.order_id=o.id
                        LEFT JOIN commercial_voucher_item_funding f ON f.order_item_id=i.id AND f.voucher_id=v.id
                        WHERE v.code IN ('TEST-SELLER-SKU', 'TEST-ADMIN-PRODUCT')
                    ) receipt;
                """)
                fixture = json.loads(allocations.stdout)
                assert fixture['data_mode'] == 'TEST' and len(fixture['rows']) == 4
                assert {(row['code'], row['sku']) for row in fixture['rows']} == {
                    (code, sku) for code in ('TEST-SELLER-SKU', 'TEST-ADMIN-PRODUCT') for sku in ('TEST-ROSE', 'TEST-MIXED')
                }
                orders = {item['voucher']: item for item in json.loads((voucher_evidence / "browser.json").read_text(encoding="utf-8"))['orders']}
                for row in fixture['rows']:
                    cap = 20000 if row['code'] == 'TEST-SELLER-SKU' else 18000
                    discount = cap if row['sku'] == 'TEST-ROSE' else 0
                    assert row['sku'] in {'TEST-ROSE', 'TEST-MIXED'}
                    assert row['discount_vnd'] == row['seller_vnd'] == discount and row['platform_vnd'] == 0
                    assert row['gross_vnd'] == (180000 if row['sku'] == 'TEST-ROSE' else 120000)
                    assert row['line_total'] == row['gross_vnd'] - discount
                    assert row['discount_amount'] == cap and row['payment_status'] == 'PENDING' and row['payment_method'] == 'COD'
                    assert row['total_amount'] == row['payment_amount'] == 300000 + row['delivery_fee'] - cap
                    assert row['order_id'] == orders[row['code']]['id'] and row['total_amount'] == orders[row['code']]['total']
                    assert row['redemptions'] == 1 and row['forged'] == 0
                (voucher_evidence / "postgres.json").write_text(json.dumps(fixture, indent=2), encoding="utf-8")
                print("PASS PostgreSQL mixed-cart item allocations, payment totals, and redemption readback", flush=True)
                return
            if verify_demo:
                subprocess.run(["node", str(ROOT / "frontend/e2e/commercial-release.mjs"), port, api, browser, "--demo-read-only"],
                               input=json.dumps(passwords), text=True, check=True, timeout=160)
                if os.getenv("COMMERCIAL_TEST_DEMO_ONLY") == "1":
                    return
                docker("rm", "-f", api)
                start_api()
                wait_browser_edge(False)
            subprocess.run(["node", str(ROOT / "frontend/e2e/commercial-release.mjs"), port, api, browser],
                           input=json.dumps(passwords), text=True, check=True, timeout=620)
        recorded = docker(*psql, "-d", DB, data=b"SELECT data_mode || ':' || source || ':' || money_version FROM commercial_order_origin;").stdout.splitlines()
        assert recorded == [b"TEST:TEST:1", b"TEST:TEST:1"]
        money = docker(*psql, "-d", DB, data=b"""
            SELECT count(*) FROM commercial_order_origin AS origin
            JOIN orders AS o ON o.id = origin.order_id
            JOIN payments AS p ON p.order_id = o.id
            WHERE origin.money_version = 1
              AND o.total_amount = p.amount
              AND o.total_amount = o.subtotal + o.delivery_fee - o.discount_amount
              AND o.subtotal - o.discount_amount =
                  (SELECT sum(i.line_total) FROM order_items AS i WHERE i.order_id = o.id)
              AND o.subtotal - o.discount_amount =
                  (SELECT sum(s.subtotal) FROM seller_orders AS s WHERE s.order_id = o.id)
              AND NOT EXISTS (
                  SELECT FROM seller_orders AS s WHERE s.order_id = o.id
                  AND (s.commission_amount + s.seller_payout <> s.subtotal + (
                           SELECT COALESCE(SUM(COALESCE(f.platform_vnd,0) + COALESCE(l.discount_vnd,0)),0)
                           FROM order_items i LEFT JOIN commercial_voucher_item_funding f ON f.order_item_id=i.id
                           LEFT JOIN commercial_loyalty_item_discount l ON l.order_item_id=i.id
                           WHERE i.order_id=o.id AND i.shop_id=s.shop_id)
                       OR s.commission_amount <> trunc(s.commission_amount))
              );
        """).stdout.strip()
        assert money == b"2"
        voucher_funding = docker(*psql, "-d", DB, data=b"""
            SELECT count(*) FROM commercial_voucher_item_funding AS f
            JOIN order_items AS i ON i.id = f.order_item_id
            JOIN orders AS o ON o.id = i.order_id
            JOIN commercial_loyalty_item_discount l ON l.order_item_id=i.id
            WHERE o.status = 'CANCELLED' AND f.discount_vnd + l.discount_vnd = o.discount_amount
              AND f.gross_vnd - f.discount_vnd - l.discount_vnd = i.line_total
              AND f.seller_vnd = 550 AND f.platform_vnd = 450 AND l.discount_vnd = 200
              AND f.terms ->> 'code' = 'TEST-EXPRESS-WHOLE'
              AND NOT EXISTS (SELECT FROM voucher_redemptions AS v WHERE v.order_id = o.id);
        """).stdout.strip()
        assert voucher_funding == b"1"
        denied = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_api; UPDATE commercial_order_origin SET source='LIVE_CUSTOMER';",
                         check=False)
        assert denied.returncode and b"permission denied" in denied.stderr
        print("PASS order provenance is immutable to the runtime and TEST remains TEST", flush=True)
        wallet_proof = docker("exec", api, "python", "-c",
            'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["prove_driver_wallet"]()')
        print(wallet_proof.stdout.decode().strip(), flush=True)
        snapshots = docker(*psql, "-d", DB, data=b"""
            SELECT count(DISTINCT origin.order_id)
              FROM public.commercial_order_origin AS origin
              JOIN public.commercial_order_minimum_payable AS snapshot USING (order_id)
              JOIN public.payments AS payment USING (order_id)
             WHERE snapshot.payable_vnd = payment.amount
               AND snapshot.payment_method = payment.method;
        """).stdout.strip()
        assert snapshots == str(len(recorded)).encode(), "Checkout origin is missing its matching minimum payable snapshot"
        print("PASS minimum payable snapshots match committed checkout payments", flush=True)
        photo = docker(*psql, "-d", DB, data=b"SELECT file_path FROM delivery_photos ORDER BY id LIMIT 1;").stdout.decode().strip()
        assert photo.startswith(f"{media_path}/")
        before = hashlib.sha256(docker("exec", api, "cat", photo).stdout).digest()
        docker("stop", "-t", "2", api)
        # The stopped --rm container may still be releasing its name. Use a
        # different container name and keep the same media volume and database.
        api += "-replacement"
        start_api()
        assert hashlib.sha256(docker("exec", api, "cat", photo).stdout).digest() == before
        if reuse_staging:
            assert docker("exec", api, "cat", f"{mount_path}/old.txt").stdout == b"old"
        print("PASS media evidence bytes and database records survive Backend replacement", flush=True)
        proof = container(f"{api}-exposure", api_image, "python", "-c",
                          'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["prove_exposure"]()',
                          values=env, flags=fixture)
        print(proof.stdout.decode().strip())
        recovery = container(
            f"{api}-qa02-recovery", api_image, "python", "-c",
            'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["prove_password_recovery"]()',
            values=env, flags=fixture + media_mount,
        )
        assert b"PASS QA-02 PostgreSQL" in recovery.stdout
        print(recovery.stdout.decode().strip(), flush=True)
        seller_inventory = container(
            f"{api}-qa05-inventory", api_image, "python", "-c",
            'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["prove_seller_inventory"]()',
            values=env, flags=fixture + media_mount,
        )
        assert b"PASS QA-05 PostgreSQL" in seller_inventory.stdout
        print(seller_inventory.stdout.decode().strip(), flush=True)
        driver_delivery = container(
            f"{api}-qa06-driver", api_image, "python", "-c",
            'import runpy; runpy.run_path("/fixtures/driver_qa06_fixture.py")["run"]()',
            values=env, flags=fixture + media_mount,
        )
        assert b"PASS QA-06 PostgreSQL" in driver_delivery.stdout
        print(driver_delivery.stdout.decode().strip(), flush=True)
        finance = container(
            f"{api}-qa07-finance", api_image, "python", "-c",
            'import runpy; runpy.run_path("/fixtures/finance_qa07_fixture.py")["run"]()',
            values=env, flags=fixture,
        )
        assert b"PASS QA-07 PostgreSQL" in finance.stdout
        print(finance.stdout.decode().strip(), flush=True)
        # Fresh runtime, same disposable database and the configured sole financial Admin.
        docker("stop", "-t", "2", api)
        api += "-finance"
        env["FINANCIAL_RECONCILIATION_ENABLED"] = "true"
        start_api()
        subprocess.run(["node", str(ROOT / "frontend/e2e/finance-qa07-postgres.mjs"), port, browser],
                       input=json.dumps(passwords), text=True, check=True, timeout=1050)
        if catalog_baseline:
            fixture_command = 'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["seed_rc_catalog"]()'
            seeded = container(f"{api}-rc-catalog", api_image, "python", "-c", fixture_command,
                               values=env, flags=fixture)
            shops = seeded.stdout.decode().strip()
            script = str(ROOT / "frontend/e2e/rc-catalog-http.mjs")
            subprocess.run(["node", script, port, "candidate", shops], check=True, timeout=360)
            docker("stop", "-t", "2", api)
            api += "-rc-baseline"
            start_api(catalog_baseline)
            subprocess.run(["node", script, port, "baseline", shops], check=True, timeout=600)
    finally:
        if rehearsal:
            docker("stop", "-t", "2", clone, check=False)
            docker("volume", "rm", clone_media, check=False)
        for name in (web, api, pg):
            docker("stop", "-t", "2", name, check=False)
        docker("network", "rm", network, check=False)
        docker("network", "rm", edge, check=False)
        docker("volume", "rm", media, check=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-staging", action="store_true")
    parser.add_argument('--costing-only', action='store_true')
    parser.add_argument("--rehearsal", action="store_true")
    parser.add_argument("--wallet-rehearsal", action="store_true", help="extend the disposable P2 rehearsal through W05")
    parser.add_argument("--operational-only", action="store_true", help="qualify nonfinancial guard on disposable P2 image/DB")
    parser.add_argument("--cod-only", action="store_true", help="qualify new COD cohort on isolated P2, never LIVE")
    parser.add_argument("--voucher-evidence", type=Path, help="run the browser and PostgreSQL voucher checks on disposable TEST")
    parser.add_argument("--auth-evidence", type=Path, help="run authentication resilience on disposable COD TEST, never cloud")
    arguments = parser.parse_args()
    if arguments.wallet_rehearsal and not arguments.rehearsal:
        parser.error("--wallet-rehearsal requires --rehearsal")
    if (arguments.operational_only or arguments.cod_only) and (arguments.rehearsal or arguments.costing_only or arguments.wallet_rehearsal):
        parser.error("--operational-only requires its own disposable fixture")
    if arguments.voucher_evidence and (arguments.rehearsal or arguments.costing_only or arguments.operational_only or arguments.cod_only or arguments.wallet_rehearsal):
        parser.error("--voucher-evidence requires its own disposable fixture")
    if arguments.auth_evidence and (not arguments.reuse_staging or arguments.rehearsal or arguments.costing_only or arguments.operational_only or arguments.cod_only or arguments.wallet_rehearsal or arguments.voucher_evidence):
        parser.error("--auth-evidence requires its own --reuse-staging disposable fixture")
    main(reuse_staging=arguments.reuse_staging, costing_only=arguments.costing_only, rehearsal=arguments.rehearsal,
         wallet_rehearsal=arguments.wallet_rehearsal, operational_only=arguments.operational_only, cod_only=arguments.cod_only,
         voucher_evidence=arguments.voucher_evidence.resolve() if arguments.voucher_evidence else None,
         auth_evidence=arguments.auth_evidence.resolve() if arguments.auth_evidence else None)

    if os.getenv("COMMERCIAL_TEST_DEMO_ONLY") != "1" and not any((
        arguments.costing_only, arguments.rehearsal, arguments.operational_only,
        arguments.cod_only, arguments.voucher_evidence, arguments.auth_evidence,
    )):
        # P2 proves historical amounts that predate the new checkout minimum.
        main(reuse_staging=arguments.reuse_staging, costing_only=True)
