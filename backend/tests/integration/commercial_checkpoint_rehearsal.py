"""Extend the existing Commercial harness with an upgraded, populated clone."""

from base64 import urlsafe_b64encode
from difflib import unified_diff
from hashlib import sha256
import os
import secrets
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time

from run_commercial_release import DB, P2_MANIFEST, PG_IMAGE


def rehearse(docker, container, psql, source, clone, network, host, mount, media, clone_media,
             fixture, env, jobs, migrator, runtime, admin_password, baseline_image, candidate, *, wallet_rehearsal=False):
    admin = {**jobs, "COMMERCIAL_INITIAL_ADMIN_EMAIL": "admin@example.org",
             "COMMERCIAL_INITIAL_ADMIN_PASSWORD": admin_password}
    container(f"{source}-old", baseline_image, "python", "-m", "app.railway_commercial", "bootstrap", values=jobs)

    def probe(server, image, command, attachments, **options):
        result = container(f"{server}-probe", image, "python", "-c", command,
                           values={**env, "PYTHONPATH":"/app", **options}, flags=fixture + attachments, check=False)
        if result.returncode:
            errors = result.stderr.decode(errors="replace").splitlines()
            safe_frames = [line.strip() for line in errors if 'File "/fixtures/' in line]
            error_type = errors[-1].split(":", 1)[0] if errors else "unknown"
            http_detail = re.fullmatch(r"AssertionError: (qa11_http=[0-9]{3}/[0-9]{3})", errors[-1]) if errors else None
            if http_detail:
                error_type += f" ({http_detail[1]})"
            raise RuntimeError("Commercial fixture failed: " + error_type + " " + "; ".join(safe_frames))

    probe(source, baseline_image, 'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["seed"]()', media)
    container(f"{source}-admin", baseline_image, "python", "-m", "app.railway_commercial", "provision-first-admin", values=admin)
    probe(source, baseline_image, 'import runpy; runpy.run_path("/fixtures/commercial_history_rehearsal.py")["seed_history"]()', media,
          FINANCIAL_RECONCILIATION_ENABLED="true")

    def sql(server, query, *, check=True):
        return docker(*(arg if arg != source else server for arg in psql), "-d", DB,
                      data=query.encode(), check=check).stdout

    tables = sql(source, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename;").decode().splitlines()
    sequences = sql(source, "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename;").decode().splitlines()
    assert all(name.isascii() and name.replace("_", "").isalnum() for name in tables + sequences)

    def history(server):
        query = "".join(f"""SELECT count(*), md5(COALESCE(string_agg(row, E'\\n' ORDER BY row COLLATE "C"), ''))
                       FROM (SELECT (to_jsonb(t)-'money_version')::text AS row FROM public.{name} t) AS vals;\n"""
                        for name in tables)
        query += "".join(f"SELECT last_value,is_called FROM public.{name};\n" for name in sequences)
        return sql(server, query)

    def dump(server, *flags):
        return docker("exec", server, "pg_dump", "-U", "postgres", "-d", DB, *flags).stdout

    def schema(server):
        def canonical_check(line):
            if b"CONSTRAINT " not in line or b" CHECK " not in line:
                return line
            def push_cast(match):
                values = match[1].split(b", ")
                if all(re.fullmatch(rb"'[A-Za-z0-9_-]+'::character varying", value) for value in values):
                    return b"ARRAY[" + b", ".join(b"(" + value + b")::text" for value in values) + b"]"
                return match[0]
            # PostgreSQL may push this immutable cast into each literal when
            # parsing restored DDL. Keep every label and all other SQL intact.
            return re.sub(rb"\(ARRAY\[([^\[\]]+)\]\)::text\[\]", push_cast, line)
        return b"\n".join(canonical_check(line) for line in dump(server, "--schema-only", "--create").splitlines()
                          if not line.startswith((b"\\restrict ", b"\\unrestrict ")))

    def compare_schema(server):
        actual = schema(server)
        if actual != baseline_schema:
            differences = list(unified_diff(baseline_schema.decode().splitlines(), actual.decode().splitlines(), n=0))
            # The dumps are from this harness's synthetic databases.
            raise AssertionError("Restored fixture schema differs:\n" + "\n".join(differences[:32]))

    def finance_totals(server):
        return sql(server, """
            SELECT (SELECT sum(total_amount) FROM orders), (SELECT sum(amount) FROM payments),
                   (SELECT sum(balance) FROM wallets), (SELECT count(*) FROM wallet_transactions),
                   (SELECT sum(credit) FROM seller_settlements),
                   (SELECT sum((details->>'goods')::numeric) FROM financial_cases WHERE status='APPLIED'),
                   (SELECT sum(available_quantity) FROM inventory_batches),
                   (SELECT count(*) FROM voucher_redemptions), (SELECT count(*) FROM delivery_photos);
        """).strip()

    def media_tar(server, attachments):
        return container(f"{server}-tar", PG_IMAGE, "tar", "--sort=name", "--mtime=@0", "-C", mount,
                         "-cf", "-", "delivery_photos/commercial-live", flags=attachments).stdout

    baseline_history, baseline_schema = history(source), schema(source)
    baseline_finance = finance_totals(source)
    assert baseline_finance.split(b"|")[:2] == [b"3300.00", b"3300.00"]
    pg_dump = dump(source, "-Fc")
    raw_media = media_tar(source, media)
    assert pg_dump.startswith(b"PGDMP") and raw_media
    key = {"CHECKPOINT_KEY": urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")}

    def cipher(blob, direction):
        return container(f"{source}-cipher", candidate, "python", "-c",
                         "import os,sys; from cryptography.fernet import Fernet; "
                         f"sys.stdout.buffer.write(Fernet(os.environ['CHECKPOINT_KEY']).{direction}(sys.stdin.buffer.read()))",
                         values=key, flags=("-i",), network_name="none", data=blob).stdout

    encrypted = tuple((cipher(raw, "encrypt"), sha256(raw).hexdigest()) for raw in (pg_dump, raw_media))
    # Keep the source stopped from serving the clone's hostname. Transfer only
    # authenticated ciphertext between the capture and restore stages.
    docker("network", "disconnect", network, source)
    assert history(source) == baseline_history and media_tar(source, media) == raw_media
    del pg_dump, raw_media
    docker("volume", "create", clone_media)
    restored_media = ("--mount", f"type=volume,source={clone_media},target={mount}")
    container(clone, PG_IMAGE, flags=("-d", "--network-alias", host, "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid"),
              values={"POSTGRES_PASSWORD": secrets.token_hex(24)})
    for _ in range(40):
        if docker("exec", clone, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode == 0:
            break
        time.sleep(.5)
    else:
        raise RuntimeError("Independent restore server did not start")
    docker("exec", "-i", clone, "psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", data=f"""
        CREATE ROLE flower_commercial_migrator LOGIN PASSWORD '{migrator}';
        CREATE ROLE flower_commercial_api LOGIN PASSWORD '{runtime}';
        CREATE ROLE flower_staging_api NOLOGIN;
        CREATE ROLE flower_staging_migrator NOLOGIN;
        CREATE DATABASE ai_flower_staging OWNER flower_staging_migrator;
        REVOKE ALL ON DATABASE ai_flower_staging FROM PUBLIC;
        GRANT CONNECT ON DATABASE ai_flower_staging TO flower_staging_api, flower_staging_migrator;
    """.encode(), values={})
    restored = []
    with TemporaryDirectory(prefix="flower-encrypted-checkpoint-") as work:
        manifest = {}
        for name, (blob, plaintext_hash) in zip(("db", "media"), encrypted):
            assert blob.startswith(b"gAAAA")
            (Path(work) / name).write_bytes(blob)
            manifest[name] = (sha256(blob).hexdigest(), plaintext_hash)
        for name, (ciphertext_hash, plaintext_hash) in manifest.items():
            blob = (Path(work) / name).read_bytes()
            assert sha256(blob).hexdigest() == ciphertext_hash
            raw = cipher(blob, "decrypt")
            assert sha256(raw).hexdigest() == plaintext_hash
            restored.append(raw)
    docker("exec", "-i", clone, "pg_restore", "--exit-on-error", "--create", "-U", "postgres", "-d", "postgres",
           data=restored[0])
    container(f"{clone}-untar", PG_IMAGE, "tar", "-xf", "-", "-C", mount, flags=("-i", *restored_media), data=restored[1])
    compare_schema(clone)
    assert history(clone) == baseline_history
    assert sha256(media_tar(clone, restored_media)).hexdigest() == encrypted[1][1]
    verify_media = 'import runpy; runpy.run_path("/fixtures/commercial_history_rehearsal.py")["verify_media"]()'
    probe(clone, baseline_image, verify_media, restored_media)
    print(f"PASS a523128 independent encrypted DB/media restore, {len(tables)} tables and {len(sequences)} sequences, schema/owner/ACL", flush=True)

    def migrate(action, *, check=True, **overrides):
        return container(f"{clone}-migration", candidate, "python", "-m", "app.commercial_p2_migration", action,
                         "--baseline", P2_MANIFEST["baseline"], "--schema-revision", P2_MANIFEST["schema_revision"],
                         values={**jobs, "RECOVERY_MODE": "true", **overrides}, check=check)

    wrong_mode = migrate("up", check=False, COMMERCIAL_DATA_MODE="LIVE")
    assert wrong_mode.returncode and b"requires TEST" in wrong_mode.stderr
    container(f"{clone}-lock", candidate, "python", "-c", '''
import os
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from app.commercial_p2_migration import migrations, run
engine = create_engine(make_url(os.environ["COMMERCIAL_MIGRATION_DATABASE_URL"]).set(drivername="postgresql+psycopg"))
with engine.connect() as owner, engine.connect() as competitor:
    owner.exec_driver_sql("SELECT pg_advisory_lock(414914069, 2)")
    try:
        run(competitor, migrations()[1], "up", True)
    except RuntimeError as error:
        assert str(error) == "Commercial migration lock is held"
    else:
        raise AssertionError("Concurrent migration entered the lock")
''', values={**jobs, "RECOVERY_MODE": "true"})
    assert b"0/14 applied" in migrate("status").stdout
    # Step three must roll back its first CREATE when its second CREATE conflicts.
    sql(clone, "SET ROLE flower_commercial_migrator; CREATE TABLE inventory_issues (fixture integer);")
    stopped = migrate("up", check=False)
    assert stopped.returncode and b"aborted at 20261130_inventory_verified_issue" in stopped.stderr, stopped.stdout
    assert b"2/14 applied" in migrate("status").stdout
    assert sql(clone, "SELECT to_regclass('inventory_pickup_confirmations') IS NULL;").strip() == b"t"
    sql(clone, "SET ROLE flower_commercial_migrator; DROP TABLE inventory_issues;")
    resumed = migrate("up")
    assert b"Applied 3/14" in resumed.stdout and b"14/14 applied" in resumed.stdout
    assert b"Applied " not in migrate("up").stdout and history(clone) == baseline_history
    assert b"reversed 14" in migrate("down").stdout
    compare_schema(clone)
    assert history(clone) == baseline_history
    assert b"14/14 applied" in migrate("up").stdout and history(clone) == baseline_history
    assert finance_totals(clone) == baseline_finance
    print("Historical fixture totals (orders/payments/wallet/ledger rows/settlement credits/refund goods/stock/voucher uses/photos): "
          + baseline_finance.decode(), flush=True)
    print("PASS P2 14 up/down/up with history; concurrent run rejected; step 3 rolled back and resumed", flush=True)

    denied = docker("exec", "-e", "PGPASSWORD", clone, "psql", "-h", "127.0.0.1", "-d", DB,
                    "-U", "flower_commercial_api", "-v", "ON_ERROR_STOP=1", "-c", "CREATE TABLE public.rehearsal_ddl(id int)",
                    values={"PGPASSWORD": runtime}, check=False)
    assert denied.returncode and b"permission denied" in denied.stderr
    for image in (baseline_image, candidate):
        result = container(f"{clone}-schema", image, "python", "-m", "app.railway_commercial", "check-schema",
                           values=env, check=False)
        assert result.returncode == 0, result.stderr.splitlines()[-1:]
    probe(clone, candidate, verify_media, restored_media)
    ready = 'import runpy; runpy.run_path("/fixtures/commercial_history_rehearsal.py")["verify_startup"]()'
    probe(clone, candidate, ready, restored_media)
    print("PASS legacy/candidate schema checks, candidate lifespan and readiness, runtime DDL denied", flush=True)

    def ledger(server):
        return sql(server, "SELECT md5(string_agg(row_to_json(t)::text,',' ORDER BY id)) FROM wallet_transactions t;")

    if wallet_rehearsal:
        from commercial_wallet_restore_w06 import rehearse_wallet
        rehearse_wallet(docker, container, clone, network, host, mount, restored_media, fixture, env,
                        migrator, runtime, candidate, probe)

    ledger_before = ledger(clone)
    webhook = 'import runpy; runpy.run_path("/fixtures/commercial_history_rehearsal.py")["replay_late"]()'
    probe(clone, candidate, webhook, restored_media, RECOVERY_MODE="true")
    probe(clone, candidate, webhook, restored_media)
    assert ledger(clone) == ledger_before
    stopped = migrate("down", check=False)
    assert stopped.returncode and b"aborted at 20261203_commercial_whole_vnd" in stopped.stderr
    assert b"14/14 applied" in migrate("status").stdout
    assert sql(clone, "SELECT to_regclass('commercial_voucher_funding_approvals') IS NOT NULL;").strip() == b"t"
    assert ledger(clone) == ledger_before
    probe(clone, candidate, ready, restored_media, RECOVERY_MODE="true")
    print("PASS signed payOS recovery 503 and replay 204; one late REVIEW, unchanged ledger, rollback refused atomically", flush=True)
    workflow = 'import runpy; runpy.run_path("/fixtures/commercial_history_rehearsal.py")["verify_upgraded_wallet_checkout"]()'
    rc = os.getenv("FINAL_RC_CLOSURE") == "1"
    flags = {"FINAL_RC_CLOSURE":"1", "FINANCIAL_RECONCILIATION_ENABLED":"true"} if rc else {}
    probe(clone, candidate, workflow, restored_media, COMMERCIAL_PILOT_CUSTOMER_IDS="[1]",
          PAYOS_PILOT_CUSTOMER_IDS="[1]", **flags)
    if rc:
        print("PASS RC two-shop finance and permissions on the restored clone", flush=True)
        print("PASS RC ticket ownership, role and session guards, and denied changes/provider calls", flush=True)
        print("RC expected=actual VND: goods 140000, freight 18000, paid 146999, refund 30000, "
              "settlement 62091/57025, post-settlement recovery 17367, debt 0, points 50->40->42, "
              "lots 5/5->3/3->4/3, waste 1, issued cost A 30000 and B unknown", flush=True)
    print("PASS QA11 upgraded clone: legacy Wallet/COD/payOS reads, Wallet checkout/replay/cancel, MIS/CSV, owner/RBAC/expiry, upload and validation",
          flush=True)
    print("QA11 VND expected=actual: 180000 goods + 9000 freight = 189000; "
          "wallet 259000 -> 70000 -> 259000; one debit + one refund; lot 7 -> 6 -> 7", flush=True)
