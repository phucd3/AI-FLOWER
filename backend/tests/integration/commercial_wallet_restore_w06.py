"""W06 extension to the Commercial fixture rehearsal. The source is generated TEST data."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from run_commercial_release import DB, MIGRATION_DIR, P2_MANIFEST, PG_IMAGE

WALLET_DB = "flower_w02_w06"
STEPS = (
    "20261205_wallet_policy_test",
    "20261205_financial_ledger_w03_test",
    "20261205_finance_ui_w04_test",
    "20261205_financial_closure_w041_test",
    "20261205_financial_sources_w05_test",
)
JOURNAL = "w06_test_migration.applied"
HISTORICAL_FIELDS = {
    "customer_wallet_fundings": ("policy_rule_ids", "policy_owner_role", "policy_applied_at"),
}
TOTALS = {
    "customer_wallet_vnd": "SELECT coalesce(sum(w.balance),0) FROM wallets w JOIN users u ON u.id=w.user_id WHERE u.role='CUSTOMER'",
    "seller_wallet_vnd": "SELECT coalesce(sum(w.balance),0) FROM wallets w JOIN users u ON u.id=w.user_id WHERE u.role='SELLER'",
    "wallet_movements": "SELECT count(*) FROM wallet_transactions",
    "order_vnd": "SELECT coalesce(sum(total_amount),0) FROM orders",
    "payment_vnd": "SELECT coalesce(sum(amount),0) FROM payments",
    "receipts": "SELECT count(*) FROM external_payment_receipts",
    "refund_cases": "SELECT count(*) FROM financial_cases WHERE kind='REFUND'",
    "seller_settlement_vnd": "SELECT coalesce(sum(credit),0) FROM seller_settlements",
    "driver_earnings": "SELECT count(*) FROM driver_earnings",
    "cod_events": "SELECT count(*) FROM delivery_events WHERE event_type LIKE 'COD%'",
    "inventory_pieces": "SELECT coalesce(sum(available_quantity),0) FROM inventory_batches",
    "variants": "SELECT count(*) FROM product_variants",
    "delivery_jobs": "SELECT count(*) FROM delivery_jobs",
    "voucher_redemptions": "SELECT count(*) FROM voucher_redemptions",
    "points_rows": "SELECT count(*) FROM crm_loyalty_ledger",
    "delivery_photos": "SELECT count(*) FROM delivery_photos",
}


def sql_bytes(step, direction):
    return (MIGRATION_DIR / f"{step}.{direction}.sql").read_text(encoding="utf-8").encode("utf-8")


def migration_manifest(steps):
    return [[name, *(sha256(sql_bytes(name, way)).hexdigest() for way in ("up", "down"))] for name in steps]


def quoted_name(name):
    assert re.fullmatch(r"[a-z_][a-z_0-9]*", name)
    return '"' + name + '"'


def journal_envelope(manifest):
    """One session lock. Each migration and its journal insert commit together."""
    expected = ",".join(f"({i},'{name}','{up}','{down}')" for i, (name, up, down) in enumerate(manifest, 1))
    plan = f"""
SET ROLE flower_commercial_migrator;
SET statement_timeout = '45s';
SET lock_timeout = '5s';
SET search_path = public, pg_catalog;
DO $guard$
BEGIN
    IF current_database() <> '{WALLET_DB}'
       OR current_setting('server_version_num')::integer / 10000 <> 16
       OR (SELECT count(*) FROM commercial_provenance WHERE data_mode='TEST') <> 1
       OR (SELECT count(*) FROM commercial_p2_migrations.applied) <> 14
       OR NOT pg_try_advisory_lock(414914069, 6)
       OR EXISTS (SELECT FROM pg_roles WHERE rolname=current_user
                  AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
       OR NOT EXISTS (SELECT FROM pg_database WHERE datname=current_database() AND pg_get_userbyid(datdba)=current_user)
    THEN RAISE EXCEPTION 'W06 requires isolated PG16, TEST provenance, P2 and the migrator lock'; END IF;
END
$guard$;
CREATE SCHEMA IF NOT EXISTS w06_test_migration;
REVOKE ALL ON SCHEMA w06_test_migration FROM PUBLIC, flower_commercial_api;
CREATE TABLE IF NOT EXISTS {JOURNAL} (
    position integer PRIMARY KEY, name text UNIQUE NOT NULL, up_sha256 char(64) NOT NULL, down_sha256 char(64) NOT NULL
);
DO $guard$
BEGIN
    IF EXISTS (
       SELECT position,name,up_sha256::text,down_sha256::text FROM {JOURNAL}
       EXCEPT SELECT * FROM (VALUES {expected}) AS manifest(position,name,up_sha256,down_sha256)
    ) OR EXISTS (
       SELECT FROM {JOURNAL} WHERE position > (SELECT count(*) FROM {JOURNAL})
    ) THEN RAISE EXCEPTION 'W06 journal differs from manifest'; END IF;
END
$guard$;
"""
    for i, (name, up, down) in enumerate(manifest, 1):
        plan += rf"""
SELECT NOT EXISTS(SELECT FROM {JOURNAL} WHERE position={i}) AS apply_w06 \gset
\if :apply_w06
BEGIN;
{sql_bytes(name, "up").decode("utf-8")}
INSERT INTO {JOURNAL} VALUES ({i},'{name}','{up}','{down}');
COMMIT;
\echo APPLIED {name}
\endif
"""
    return plan


def rehearse_wallet(docker, container, source, network, host, mount, source_media, fixture, env, migrator, runtime,
                    candidate, probe):
    assert docker("network","inspect","--format","{{.Internal}}",network).stdout.strip()==b"true"
    key = {"CHECKPOINT_KEY": urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")}
    wallet, forward = source + "-wallet", source + "-forward"
    volumes = [wallet + "-media", forward + "-media"]
    manifest = migration_manifest(STEPS)
    p2_files = migration_manifest(P2_MANIFEST["steps"])
    print("W06_MANIFEST " + json.dumps({"p2": p2_files, "wallet": manifest}), flush=True)

    def psql(server, db, statement, *, check=True):
        return docker("exec", "-i", server, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
                      "-U", "postgres", "-d", db, data=statement.encode("utf-8"), check=check)

    def scalar(server, db, statement):
        return psql(server, db, statement).stdout.decode().strip()

    def dump(server, db, *flags):
        return docker("exec", server, "pg_dump", "-U", "postgres", "-d", db, *flags).stdout

    def media_tar(server, binding):
        return container(server+"-w06-tar", PG_IMAGE, "tar", "--sort=name", "--mtime=@0",
                         "-C", mount, "-cf", "-", ".", flags=binding, network_name="none").stdout

    def schema(server, db):
        # Ignore random pg_dump restrict keys. Owner/ACL, indexes, constraints and triggers remain in the comparison.
        content = dump(server, db, "--schema-only")
        return b"\n".join(line for line in content.splitlines() if not line.startswith((b"\\restrict ", b"\\unrestrict ")))

    def snapshot(server, db, names=None, *, historical=False):
        tables = names or scalar(server, db, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1").splitlines()
        projections = []
        for name in tables:
            project = "to_jsonb(t)"
            if historical and name in HISTORICAL_FIELDS:
                extras = ",".join(f"'{column}'" for column in HISTORICAL_FIELDS[name])
                project += f"-ARRAY[{extras}]"
            table = quoted_name(name)
            projections.append(
                f"SELECT '{name}',count(*),encode(sha256(convert_to(coalesce(string_agg(row,E'\\n' ORDER BY row COLLATE \"C\"),''),"
                f"'UTF8')),'hex') FROM (SELECT ({project})::text AS row FROM public.{table} t) q")
        return scalar(server, db, "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SET LOCAL TIME ZONE 'UTC'; "
                      + ";".join(projections) + "; COMMIT;").splitlines()

    def sequences(server, db):
        names = scalar(server, db, "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY 1").splitlines()
        return scalar(server, db, ";".join(f"SELECT '{name}',last_value,is_called FROM public.{quoted_name(name)}"
                                           for name in names))

    def totals(server, db):
        args = ",".join(f"'{name}',({sql})" for name, sql in TOTALS.items())
        return json.loads(scalar(server, db, f"SELECT json_build_object({args})"),parse_float=str)

    def cipher(blob, operation):
        command = ("import os,sys; from cryptography.fernet import Fernet; "
                   f"sys.stdout.buffer.write(Fernet(os.environ['CHECKPOINT_KEY']).{operation}(sys.stdin.buffer.read()))")
        return container(source+"-w06-cipher", candidate, "python", "-c", command,
                         values=key, flags=("-i",), network_name="none", data=blob).stdout

    def checkpoint(location, server, database, binding):
        result = {}
        for filename, raw in (("database", dump(server, database, "-Fc")), ("media", media_tar(server,binding))):
            encrypted = cipher(raw, "encrypt")
            assert encrypted.startswith(b"gAAAA")
            file = location / filename
            file.write_bytes(encrypted)
            result[filename] = {"file":file, "plain":sha256(raw).hexdigest(),
                                "encrypted":sha256(encrypted).hexdigest()}
        print("W06_CHECKPOINT "+json.dumps({label:{k:v for k,v in item.items() if k!="file"}
                                            for label,item in result.items()}), flush=True)
        return result

    def restore(backup, server, database, volume):
        docker("volume","create",volume)
        bind = ("--mount",f"type=volume,source={volume},target={mount}")
        container(server, PG_IMAGE, values={"POSTGRES_PASSWORD":secrets.token_hex(24)},
                  flags=("-d","--tmpfs","/var/lib/postgresql/data:rw,noexec,nosuid"))
        for _ in range(40):
            if not docker("exec",server,"pg_isready","-h","127.0.0.1","-U","postgres",check=False).returncode:
                break
            sleep(.5)
        else:
            raise RuntimeError("Independent W06 PostgreSQL did not start")
        assert docker("inspect","--format","{{.HostConfig.NetworkMode}}",server).stdout.strip()==network.encode()
        assert all(re.fullmatch(r"[a-f0-9]{48}",credential) for credential in (migrator,runtime))
        psql(server,"postgres",f"""
            CREATE ROLE flower_commercial_migrator LOGIN PASSWORD '{migrator}';
            CREATE ROLE flower_commercial_api LOGIN PASSWORD '{runtime}';
            CREATE ROLE flower_staging_migrator NOLOGIN;
            CREATE ROLE flower_staging_api NOLOGIN;
            CREATE DATABASE ai_flower_staging OWNER flower_staging_migrator;
            REVOKE ALL ON DATABASE ai_flower_staging FROM PUBLIC;
            GRANT CONNECT ON DATABASE ai_flower_staging TO flower_staging_api, flower_staging_migrator;
            CREATE DATABASE {quoted_name(database)} OWNER flower_commercial_migrator;
            REVOKE ALL ON DATABASE {quoted_name(database)} FROM PUBLIC;
            GRANT CONNECT ON DATABASE {quoted_name(database)} TO flower_commercial_api;
        """)
        decoded = {}
        for label,item in backup.items():
            blob=item["file"].read_bytes()
            assert sha256(blob).hexdigest()==item["encrypted"]
            raw=cipher(blob,"decrypt")
            assert sha256(raw).hexdigest()==item["plain"]
            decoded[label]=raw
        assert decoded["database"].startswith(b"PGDMP")
        docker("exec","-i",server,"pg_restore","--single-transaction","--exit-on-error","-U","postgres","-d",database,
               data=decoded["database"])
        container(server+"-w06-untar",PG_IMAGE,"tar","-xf","-","-C",mount,
                  flags=("-i",*bind),network_name="none",data=decoded["media"])
        assert sha256(media_tar(server,bind)).hexdigest()==backup["media"]["plain"]
        return bind

    def authorize_network(server):
        docker("network","disconnect",network,server)
        docker("network","connect","--alias",host,network,server)

    try:
        with TemporaryDirectory(prefix="flower-w06-fixture-") as work:
            start_dir,end_dir=[Path(work)/label for label in ("baseline","forward")]
            start_dir.mkdir()
            end_dir.mkdir()
            began=monotonic()
            journal=scalar(source,DB,"SELECT position,name,digest FROM commercial_p2_migrations.applied ORDER BY position")
            expected_p2="\n".join(f"{i}|{name}|"+sha256(b"\0".join(
                b"\n".join(sql_bytes(name,direction).strip().splitlines()[1:-1]) for direction in ("up","down"))).hexdigest()
                for i,name in enumerate(P2_MANIFEST["steps"],1))
            assert journal==expected_p2
            history=snapshot(source,DB,historical=True)
            names=[row.split("|",1)[0] for row in history]
            seq=sequences(source,DB)
            before=totals(source,DB)
            first=checkpoint(start_dir,source,DB,source_media)
            binding=restore(first,wallet,WALLET_DB,volumes[0])
            assert snapshot(wallet,WALLET_DB,names,historical=True)==history
            assert sequences(wallet,WALLET_DB)==seq
            assert scalar(source,DB,"SELECT system_identifier FROM pg_control_system()")!=scalar(
                wallet,WALLET_DB,"SELECT system_identifier FROM pg_control_system()")
            reference_schema=schema(wallet,WALLET_DB)
            assert totals(wallet,WALLET_DB)==before
            print("PASS W06 encrypted post-P2 DB/media checkpoint restored; "
                  f"{len(history)} historical table projections; restore-to-verify {monotonic()-began:.3f}s",flush=True)

            plan=journal_envelope(manifest)
            # The second CREATE of the last step fails. The first CREATE and the journal insert must roll back.
            psql(wallet,WALLET_DB,"SET ROLE flower_commercial_migrator; CREATE TABLE public.w05_cod_surplus(fixture int);")
            stopped=psql(wallet,WALLET_DB,plan,check=False)
            assert stopped.returncode and b'w05_cod_surplus' in stopped.stderr
            assert scalar(wallet,WALLET_DB,f"SELECT count(*) FROM {JOURNAL}")=="4"
            assert scalar(wallet,WALLET_DB,"SELECT to_regclass('public.w05_driver_fee_debit') IS NULL")=="t"
            psql(wallet,WALLET_DB,"SET ROLE flower_commercial_migrator; DROP TABLE public.w05_cod_surplus;")
            assert psql(wallet,WALLET_DB,plan).stdout.count(b"APPLIED ")==1
            assert b"APPLIED " not in psql(wallet,WALLET_DB,plan).stdout
            assert scalar(wallet,WALLET_DB,f"SELECT count(*) FROM {JOURNAL}")=="5"
            assert scalar(wallet,WALLET_DB,"SELECT position,name,digest FROM commercial_p2_migrations.applied ORDER BY position")==journal
            assert snapshot(wallet,WALLET_DB,names,historical=True)==history
            assert all(item in sequences(wallet,WALLET_DB).splitlines() for item in seq.splitlines())
            after=totals(wallet,WALLET_DB)
            assert after==before
            assert scalar(wallet,WALLET_DB,"""
                SELECT NOT has_schema_privilege('flower_commercial_api','public','CREATE')
                    AND NOT has_schema_privilege('flower_commercial_api','w06_test_migration','USAGE')
                    AND NOT has_table_privilege('flower_commercial_api','public.w05_cod_surplus','INSERT,UPDATE,DELETE')
                    AND has_table_privilege('flower_commercial_api','public.w05_cod_surplus','SELECT')
                    AND NOT EXISTS (SELECT FROM pg_constraint WHERE connamespace='public'::regnamespace
                                    AND conrelid::regclass::text ~ '^(w0[345]|payment_policy)' AND NOT convalidated)
                    AND NOT EXISTS (SELECT FROM wallets WHERE balance<0)
            """)=="t"
            forbidden=psql(wallet,WALLET_DB,"SET ROLE flower_commercial_api; CREATE TABLE public.w06_denied(id int);",check=False)
            assert forbidden.returncode and b"permission denied" in forbidden.stderr
            assert reference_schema!=schema(wallet,WALLET_DB)
            print("W06_INVARIANTS "+json.dumps({"before":before,"after":after}),flush=True)
            print("PASS W06 journals 14/14 + 5/5, injected failure 4/5, resume, no-op replay, ACL/FK checks",flush=True)

            # Keep the upgraded database and stop all previous probes before starting a fresh runtime.
            # The Commercial image expects its production-shaped database name, never the W fixture name.
            psql(wallet,WALLET_DB,"""
                SET ROLE flower_commercial_migrator;
                INSERT INTO public.w041_provenance_review(id,source_kind,source_ref,maker_id,request_key,reason,evidence)
                SELECT gen_random_uuid(),'DRIVER_FEE','W06-MISSING-DEBIT',id,gen_random_uuid(),'Missing source','W06 fixture ticket'
                FROM public.users WHERE role='ADMIN' ORDER BY id LIMIT 1;
            """)
            refused=psql(wallet,WALLET_DB,"BEGIN; SET ROLE flower_commercial_migrator;\n"+
                         "\n".join(sql_bytes(name,"down").decode("utf-8") for name in reversed(STEPS))+"\nCOMMIT;",check=False)
            assert refused.returncode and b"W04.1" in refused.stderr
            assert scalar(wallet,WALLET_DB,f"SELECT count(*) FROM {JOURNAL}")=="5"
            assert scalar(wallet,WALLET_DB,"SELECT count(*) FROM w041_provenance_review WHERE source_ref='W06-MISSING-DEBIT'")=="1"

            psql(wallet,"postgres",f"ALTER DATABASE {quoted_name(WALLET_DB)} RENAME TO {DB}")
            docker("network","disconnect",network,source)
            try:
                authorize_network(wallet)
                smoke='import runpy; runpy.run_path("/fixtures/w06_commercial_http_probe.py")["exercise"]()'
                probe(wallet,candidate,smoke,binding,COMMERCIAL_DEMO_READ_ONLY="true",RECOVERY_MODE="false")
                probe(wallet,candidate,smoke,binding,COMMERCIAL_DEMO_READ_ONLY="false",RECOVERY_MODE="false",
                      W06_MOCK_RECEIPT="true")
                assert scalar(wallet,DB,"SELECT count(*) FROM external_payment_receipts WHERE transaction_id='W06-mock-late' AND disposition='REVIEW'")=="1"
                probe(wallet,candidate,smoke,binding,COMMERCIAL_DEMO_READ_ONLY="false",RECOVERY_MODE="true",
                      W06_EXPECT_RECEIPT="true")
                recovery_start=monotonic()
                rpo_seconds=recovery_start-began
                final_state=snapshot(wallet,DB)
                final_sequences=sequences(wallet,DB)
                final_schema=schema(wallet,DB)
                final=checkpoint(end_dir,wallet,DB,binding)
                assert final["media"]["plain"]==first["media"]["plain"]
                docker("network","disconnect",network,wallet)
                new_binding=restore(final,forward,DB,volumes[1])
                assert snapshot(forward,DB)==final_state
                assert sequences(forward,DB)==final_sequences
                assert schema(forward,DB)==final_schema
                authorize_network(forward)
                probe(forward,candidate,smoke,new_binding,COMMERCIAL_DEMO_READ_ONLY="false",RECOVERY_MODE="true",
                      W06_EXPECT_RECEIPT="true")
                probe(forward,candidate,smoke,new_binding,COMMERCIAL_DEMO_READ_ONLY="true",RECOVERY_MODE="false")
                # Repeat the same signed provider fixture on the recovered DB after the controlled demo check.
                probe(forward,candidate,smoke,new_binding,COMMERCIAL_DEMO_READ_ONLY="false",RECOVERY_MODE="false",
                      W06_MOCK_RECEIPT="true")
                assert scalar(forward,DB,"SELECT count(*) FROM external_payment_receipts WHERE transaction_id='W06-mock-late' AND disposition='REVIEW'")=="1"
                assert scalar(forward,DB,"SELECT count(*) FROM w041_provenance_review WHERE source_ref='W06-MISSING-DEBIT'")=="1"
                assert scalar(forward,DB,"SELECT count(*) FROM wallet_transactions")==str(before["wallet_movements"])
                assert totals(forward,DB)["customer_wallet_vnd"]==before["customer_wallet_vnd"]
                assert scalar(forward,DB,f"SELECT count(*) FROM {JOURNAL}")=="5"
                print("W06_RECOVERY "+json.dumps({"fixture_checkpoint_age_seconds":round(rpo_seconds,3),
                      "forward_restore_to_verified_seconds":round(monotonic()-recovery_start,3),
                      "post_checkpoint_receipts_preserved":1,"balance_vnd_change":0}),flush=True)
            finally:
                docker("network","connect","--alias",host,network,source)
            print("PASS W06 old immutable Backend Demo, writer/callback freeze, down refusal, independent forward restore and replay",flush=True)
    finally:
        for server in (forward,wallet):
            docker("stop","-t","2",server,check=False)
        for volume in volumes:
            docker("volume","rm",volume,check=False)
