"""Run guarded integration tests against a new local PostgreSQL container."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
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
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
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


def run_suite(work: str, env: dict) -> int:
    integration = Path(__file__).resolve().parent
    subprocess.run(
        [sys.executable, str(integration / "safety.py"), "--prepare-schema"],
        cwd=work, env=env, check=True,
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=line", "-p", "no:cacheprovider", str(integration)],
        cwd=work, env=env, timeout=180,
    )
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-check", action="store_true", help="Validate a logical restore into a second disposable database")
    args = parser.parse_args()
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
            status = run_suite(work, env)
            if status == 0 and args.restore_check:
                verify_restore(docker, container, database, Path(work) / "media", env)
            return status
    finally:
        subprocess.run([docker, "stop", container], capture_output=True, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
