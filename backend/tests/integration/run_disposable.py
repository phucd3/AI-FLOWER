"""Run guarded integration tests against a new local PostgreSQL container."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from uuid import uuid4


IMAGE = "pgvector/pgvector:0.8.7-pg16-trixie"
ROLE = "flowerai_test"


def local_docker() -> str:
    docker = shutil.which("docker")
    if not docker:
        raise SystemExit("Docker is required for isolated PostgreSQL tests")
    host = os.environ.get("DOCKER_HOST") or subprocess.check_output(
        [docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
    ).strip()
    if not host.startswith(("npipe://", "unix://")):
        raise SystemExit("The PostgreSQL test runner requires a local Docker engine")
    return docker


def wait_for_db(command: list[str], database: str) -> None:
    for _ in range(80):
        result = subprocess.run(
            command + ["pg_isready", "-h", "127.0.0.1", "-U", ROLE, "-d", database],
            capture_output=True,
        )
        if result.returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError("Disposable database failed to start")


def verify_restore(docker: str, container: str, database: str, media: Path, env: dict) -> None:
    command = [docker, "exec", container]
    restored = f"{database}_restore"

    def query(target: str, sql: str) -> str:
        return subprocess.check_output(
            command + ["psql", "-v", "ON_ERROR_STOP=1", "-XAt", "-U", ROLE, "-d", target, "-c", sql],
            text=True,
        ).strip()

    def drill(phase, target):
        target_env = env.copy()
        host = env["DATABASE_URL"].rsplit("/", 1)[0]
        target_env.update(AI_FLOWER_IT_DB_NAME=target, DATABASE_URL=f"{host}/{target}",
                          TEST_DATABASE_URL=f"{host}/{target}")
        subprocess.run([sys.executable, str(Path(__file__).with_name("recovery_drill.py")), phase],
                       cwd=media.parent, env=target_env, check=True, timeout=60)

    drill("seed", database)
    snapshot = """
        SELECT current_database(), extversion, (SELECT count(*) FROM orders),
               (SELECT count(*) FROM wallet_transactions), (SELECT count(*) FROM products),
               (SELECT sum(total_amount) FROM orders), (SELECT sum(amount) FROM wallet_transactions),
               (SELECT sum(balance) FROM wallets), (SELECT count(*) FROM delivery_quote_redemptions)
        FROM pg_extension WHERE extname = 'vector'
    """
    identity = query(database, snapshot).split("|")
    assert len(identity) == 9 and identity[0] == database and int(identity[-1]) >= 1
    archive = subprocess.check_output(
        command + ["pg_dump", "-Fc", "--no-owner", "--no-acl", "-U", ROLE, "-d", database]
    )
    assert archive.startswith(b"PGDMP")
    public_query = "SELECT image_url FROM products WHERE image_url = '/media/release-restore-product.png'"
    proof_query = "SELECT file_path FROM delivery_photos WHERE original_filename = 'release-restore-proof.png'"
    public_url = query(database, public_query)
    assert public_url == "/media/release-restore-product.png"
    public = media / "release-restore-product.png"
    proof = Path(query(database, proof_query)).resolve()
    assert proof.name == "release-restore-proof.png" and proof.is_relative_to(media.resolve())
    digests = {file: sha256(file.read_bytes()).digest() for file in (public, proof)}
    media_archive = shutil.make_archive(str(media.parent / "media-backup"), "zip", media)
    checkpoint = time.monotonic()

    # Simulate a post-checkpoint write to both isolated stores.
    drill("after-checkpoint", database)
    query(database, "UPDATE products SET image_url = '/media/after-checkpoint.png' "
                    "WHERE image_url = '/media/release-restore-product.png'")
    assert not query(database, public_query)
    public.write_bytes(b"post-checkpoint update")
    assert sha256(public.read_bytes()).digest() != digests[public]
    recovery_started = time.monotonic()
    print(f"Disposable checkpoint-to-failure interval: {recovery_started - checkpoint:.2f}s", flush=True)
    subprocess.run(command + ["createdb", "-U", ROLE, restored], check=True)
    subprocess.run(
        [docker, "exec", "-i", container, "pg_restore", "--exit-on-error", "--single-transaction",
         "--no-owner", "-U", ROLE, "-d", restored],
        input=archive,
        check=True,
    )
    assert query(restored, snapshot).split("|") == [restored, *identity[1:]]
    constraints = """
        SELECT count(*) FROM pg_constraint
        WHERE contype IN ('f','u','c','p') AND connamespace = 'public'::regnamespace
    """
    count = query(database, constraints)
    assert int(count) > 0 and query(restored, constraints) == count
    assert query(restored, public_query) == public_url and Path(query(restored, proof_query)).resolve() == proof
    # Proof rows use absolute paths. Restore media at the same application mount path.
    media.rename(media.parent / "media-after-checkpoint")
    shutil.unpack_archive(media_archive, media)
    assert all(sha256(file.read_bytes()).digest() == digest for file, digest in digests.items())
    drill("verify", restored)
    print(f"Disposable recovery through callback and worker verification: {time.monotonic() - recovery_started:.2f}s")
    print(f"PASS PostgreSQL {query(database, 'SHOW server_version')} with pgvector {identity[1]}")
    print(f"PASS disposable DB and media rollback: matching counts, {count} constraints, public and private file hashes")

    older_schema = subprocess.check_output(
        command + ["pg_dump", "-Fp", "--schema-only", "--no-owner", "--no-acl", "-U", ROLE, "-d", database,
                   "--exclude-table=public.routing_location_approvals",
                   "--exclude-table=public.delivery_quote_redemptions",
                   "--exclude-table=public.dispatch_route_claims"]
    )
    upgrade = f"{database}_upgrade"
    subprocess.run(command + ["createdb", "-U", ROLE, upgrade], check=True)
    psql_upgrade = [docker, "exec", "-i", container, "psql", "-q", "-v", "ON_ERROR_STOP=1", "-U", ROLE, "-d", upgrade]
    subprocess.run(psql_upgrade, input=older_schema, check=True, capture_output=True)
    migrations = Path(__file__).resolve().parents[2]
    for _ in range(2):
        for name in ("migrate_routing_release_gate_postgresql.sql", "migrate_dispatch_route_claims_postgresql.sql"):
            subprocess.run(psql_upgrade, input=(migrations / name).read_bytes(), check=True, capture_output=True)
    assert query(upgrade, constraints) == count
    print("PASS additive routing migration applied twice to a schema without the new tables")


def integration_environment(container: str, database: str, port: int, work: str) -> dict:
    backend = Path(__file__).resolve().parents[2]
    integration = Path(__file__).resolve().parent
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA",
               "LOCALAPPDATA", "PSYCOPG_IMPL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    url = f"postgresql+psycopg://{ROLE}@127.0.0.1:{port}/{database}"
    env.update(
        APP_ENV="integration-test", AI_FLOWER_IT_DB_NAME=database, AI_FLOWER_IT_CONTAINER_ID=container,
        DATABASE_URL=url, TEST_DATABASE_URL=url, PYTHONPATH=str(backend), PYTHONDONTWRITEBYTECODE="1",
        MEDIA_ROOT=str(Path(work) / "media"), TEMP=work, TMP=work, TMPDIR=work,
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET", "RECOVERY_DRILL_SIGNING_KEY"):
        env[key] = secrets.token_hex(32)
    return env


def run_suite(work: str, env: dict, target: str | None = None) -> int:
    integration = Path(__file__).resolve().parent
    target_path = str(integration / target) if target else str(integration)
    subprocess.run(
        [sys.executable, str(integration / "safety.py"), "--prepare-schema"],
        cwd=work, env=env, check=True,
    )
    # Exercise the explicit local release migrations against the disposable DB
    # instead of relying on SQLAlchemy create_all to bootstrap release tables.
    docker = local_docker()
    command = [docker, "exec", "-i", env["AI_FLOWER_IT_CONTAINER_ID"], "psql", "-Xq",
               "-v", "ON_ERROR_STOP=1", "-U", ROLE, "-d", env["AI_FLOWER_IT_DB_NAME"]]
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    for stem in ("20261124_seller_finance_delivery_calendar", "20261125_financial_reconciliation"):
        subprocess.run(command, input=(migrations / f"{stem}.up.sql").read_bytes(),
                       check=True, capture_output=True)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "--tb=short", "-p", "no:cacheprovider", target_path],
        cwd=work, env=env, timeout=2400 if env.get("AI_PHASE3_EMBEDDING_APPROVED") == "1" else 180,
    )
    return result.returncode


def run_payos_suite(docker: str, container: str, port: int, work: str, env: dict) -> int:
    """Provision the mock payOS role/migration fixture inside the disposable container."""
    database = "ai_flower_staging"
    marker = secrets.token_hex(32)
    command = [docker, "exec", container]
    subprocess.run(command + ["createuser", "-U", ROLE, "--superuser", "postgres"], check=True)
    subprocess.run(command + ["createdb", "-U", "postgres", database], check=True)
    subprocess.run(
        command + ["psql", "-q", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", database, "-c",
                   f"CREATE TABLE payos_test_sentinel (marker text); INSERT INTO payos_test_sentinel VALUES ('{marker}');"],
        check=True,
    )
    test = Path(__file__).resolve().parents[1] / "test_payos_checkout.py"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", str(test)],
        cwd=work, timeout=120, env={
            **env, "FLOWER_PAYOS_TEST_DSN": f"postgresql://postgres@127.0.0.1:{port}/{database}",
            "FLOWER_PAYOS_TEST_MARKER": marker,
        },
    )
    return result.returncode


def run_admin_browser_suite(docker: str, container: str, port: int, work: str, env: dict) -> int:
    """Exercise the Admin reconciliation UI against a separate disposable PG database."""
    backend = Path(__file__).resolve().parents[2]
    frontend = backend.parent / "frontend"
    database = f"ai_flower_it_admin_{uuid4().hex[:10]}"
    docker_exec = [docker, "exec", container]
    subprocess.run(docker_exec + ["createdb", "-U", ROLE, database], check=True, capture_output=True)
    browser_env = env.copy()
    url = f"postgresql+psycopg://{ROLE}@127.0.0.1:{port}/{database}"
    password = secrets.token_urlsafe(24)
    browser_env.update(
        APP_ENV="integration-test", AI_FLOWER_IT_DB_NAME=database, DATABASE_URL=url, TEST_DATABASE_URL=url,
        SELLER_FINANCE_ENABLED="true", FINANCIAL_RECONCILIATION_ENABLED="true",
        FINANCIAL_ADMIN_USER_IDS="[20,30]", ADMIN_FINANCE_E2E_PASSWORD=password,
        MEDIA_ROOT=str(Path(work) / "admin-browser-media"),
    )
    if os.name == "nt":
        chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        if chrome.is_file():
            browser_env["BROWSER_EXECUTABLE"] = str(chrome)
    prepare_env = browser_env.copy()
    prepare_env["SELLER_FINANCE_ENABLED"] = "false"
    prepare_env["FINANCIAL_RECONCILIATION_ENABLED"] = "false"
    prepare = subprocess.run([sys.executable, str(Path(__file__).with_name("safety.py")), "--prepare-schema"],
                             cwd=work, env=prepare_env, timeout=60, capture_output=True, text=True)
    if prepare.returncode:
        raise RuntimeError("Admin E2E PostgreSQL schema preparation failed: " + prepare.stderr.strip())
    psql = [docker, "exec", "-i", container, "psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-U", ROLE, "-d", database]
    migrations = backend / "migrations"
    for stem in ("20261124_seller_finance_delivery_calendar", "20261125_financial_reconciliation"):
        subprocess.run(psql, input=(migrations / f"{stem}.up.sql").read_bytes(), check=True, capture_output=True)
    seed = subprocess.check_output(
        [sys.executable, str(Path(__file__).with_name("seed_admin_finance_browser.py"))],
        cwd=work, env=browser_env, text=True, timeout=45,
    )
    fixture = json.loads(seed)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        api_port = listener.getsockname()[1]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        frontend_port = listener.getsockname()[1]
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for the Admin browser check")
    npm_cli = Path(node).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if not npm_cli.is_file():
        raise RuntimeError("npm CLI was not found alongside Node.js")
    api = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port),
         "--log-level", "error", "--no-access-log"],
        cwd=backend, env=browser_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    web_env = browser_env.copy()
    web_env["E2E_API_TARGET"] = f"http://127.0.0.1:{api_port}"
    frontend_process = None
    try:
        frontend_process = subprocess.Popen(
            [node, str(npm_cli), "run", "dev", "--", "--config", "vite.config.e2e.js", "--host", "127.0.0.1",
             "--port", str(frontend_port), "--strictPort"],
            cwd=frontend, env=web_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for url_to_probe in (f"http://127.0.0.1:{api_port}/ready", f"http://127.0.0.1:{frontend_port}/login"):
            for _ in range(100):
                if api.poll() is not None or frontend_process.poll() is not None:
                    raise RuntimeError("Local Admin browser service stopped before readiness")
                try:
                    with urlopen(url_to_probe, timeout=1) as response:
                        if response.status < 500:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Local Admin browser service did not become ready")
        test = frontend / "e2e" / "admin-finance-postgres.mjs"
        result = subprocess.run(
            [node, str(test), "check", f"http://127.0.0.1:{frontend_port}", fixture["case_id"],
             str(fixture["shop_id"])],
            cwd=frontend, env=browser_env,
            input=json.dumps({"password": password, "parcelId": fixture["parcel_id"]}),
            text=True, timeout=180,
        )
        return result.returncode
    finally:
        for process in (frontend_process, api):
            if process is None:
                continue
            process.terminate()
        for process in (frontend_process, api):
            if process is None:
                continue
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        subprocess.run(docker_exec + ["dropdb", "-U", ROLE, database], check=False, capture_output=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-check", action="store_true", help="Validate a logical restore into a second disposable database")
    parser.add_argument("--payos-check", action="store_true", help="Run mock payOS tests against a separate disposable database")
    parser.add_argument("--payos-only", action="store_true", help="Run only the disposable PostgreSQL payOS and checkout concurrency suite")
    parser.add_argument("--admin-browser-check", action="store_true", help="Run the Admin Playwright E2E against isolated PostgreSQL")
    parser.add_argument("--admin-browser-only", action="store_true", help="Run only the isolated PostgreSQL Admin Playwright E2E")
    parser.add_argument("--target", type=str, default=None, help="Specific test file to run in integration")
    parser.add_argument("--test-deps", type=Path, action="append", default=[],
                        help="Explicit local directory with integration test dependencies")
    parser.add_argument("--gemini-free-tier-confirmed", action="store_true",
                        help="Allow the bounded live Gemini smoke on a synthetic disposable catalog only")
    parser.add_argument("--phase3-cache-replay", action="store_true", help="Replay Phase 3 without a provider key or network calls")
    parser.add_argument("--gemini-requests", type=int, choices=range(1, 81), default=2)
    parser.add_argument("--gemini-pacing-seconds", type=float, default=6)
    args = parser.parse_args()
    if args.payos_only and (args.restore_check or args.target or args.admin_browser_only or args.admin_browser_check):
        parser.error("--payos-only runs only the payOS and checkout concurrency suite")
    if args.phase3_cache_replay and (args.target != "test_ai_phase3_catalog_live.py" or args.gemini_free_tier_confirmed):
        parser.error("Cache replay requires the Phase 3 catalog target and excludes live mode")
    live_gemini_key = os.environ.get("AI_EMBEDDING_API_KEY") if args.gemini_free_tier_confirmed else None
    live_targets = {"test_ai_phase2_gemini_live.py", "test_ai_phase3_catalog_live.py"}
    if args.gemini_free_tier_confirmed and (args.target not in live_targets or not live_gemini_key):
        parser.error("Gemini live mode requires an exact evaluation target and AI_EMBEDDING_API_KEY")
    if not 2 <= args.gemini_pacing_seconds <= 25:
        parser.error("Gemini pacing must be between 2 and 25 seconds")
    dependency_paths = [path.resolve(strict=True) for path in args.test_deps]
    if not all(path.is_dir() for path in dependency_paths):
        parser.error("--test-deps must name directories")
    docker = local_docker()
    suffix = uuid4().hex[:9]
    database = f"ai_flower_it_release_{suffix}"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    container = subprocess.check_output(
        [docker, "run", "--rm", "--pull", "never", "-d", "--name", f"ai-flower-it-release-{suffix}",
         "--label", "ai-flower.environment=integration-test", "--label", "ai-flower.task=sprint17",
         "-e", f"POSTGRES_USER={ROLE}", "-e", f"POSTGRES_DB={database}", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
         "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid", "-p", f"127.0.0.1:{port}:5432", IMAGE],
        text=True,
    ).strip()
    try:
        wait_for_db([docker, "exec", container], database)
        with tempfile.TemporaryDirectory(prefix="release-pg-") as work:
            env = integration_environment(container, database, port, work)
            env["PYTHONPATH"] = os.pathsep.join([env["PYTHONPATH"], *map(str, dependency_paths)])
            if args.target:
                env["AI_FLOWER_IT_TARGET"] = args.target
            if args.phase3_cache_replay:
                env["AI_PHASE3_CACHE_REPLAY"] = "1"
            if live_gemini_key:
                env["AI_PHASE2_LIVE_GEMINI_APPROVED"] = "1"
                env["AI_EMBEDDING_API_KEY"] = live_gemini_key
                if args.target == "test_ai_phase3_catalog_live.py":
                    env.update(AI_PHASE3_EMBEDDING_APPROVED="1", AI_PHASE3_REQUESTS=str(args.gemini_requests),
                               AI_PHASE3_PACING_SECONDS=str(args.gemini_pacing_seconds))
            status = 0 if args.admin_browser_only or args.payos_only else run_suite(work, env, target=args.target)
            if status == 0 and args.restore_check:
                verify_restore(docker, container, database, Path(work) / "media", env)
            if args.payos_check or args.payos_only:
                payment_status = run_payos_suite(docker, container, port, work, env)
                status = status or payment_status
            if (args.admin_browser_check or args.admin_browser_only) and status == 0:
                browser_status = run_admin_browser_suite(docker, container, port, work, env)
                status = status or browser_status
            return status
    finally:
        subprocess.run([docker, "stop", container], capture_output=True, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
