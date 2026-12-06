"""Boot the candidate source against a synthetic Commercial P2-only database."""

import json
import os
from pathlib import Path
import secrets
import subprocess
from time import sleep
from uuid import uuid4
from w07_evidence import export_identity, run_context

ROOT = Path(__file__).resolve().parents[2]
API = os.environ["COMMERCIAL_TEST_API_IMAGE"]


def docker(*args, data=None, check=True, timeout=60):
    result = subprocess.run(
        ["docker", *args], input=data, capture_output=True, timeout=timeout
    )
    if check and result.returncode:
        raise RuntimeError("P2 contract Docker operation failed")
    return result


def create(server, *, source):
    docker(
        "run",
        "--rm",
        "-d",
        "--pull",
        "never",
        "--network",
        "none",
        "--name",
        server,
        "--label",
        "ai-flower.environment=integration-test",
        "--pids-limit",
        "120",
        "--memory",
        "512m",
        "--cpus",
        "2",
        "--tmpfs",
        "/var/lib/postgresql/data:rw,nosuid,nodev,size=256m",
        "-e",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "-e",
        "POSTGRES_DB=flower_w02_policy",
        "pgvector/pgvector@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f",
    )


def proof(server):
    details = docker("inspect", server).stdout
    spec = json.loads(details)[0]
    if not (
        spec["HostConfig"]["NetworkMode"] == "none"
        and (not spec["HostConfig"]["PortBindings"])
    ):
        raise RuntimeError("Runtime contract failed")
    if not spec["Config"]["Labels"]["ai-flower.environment"] == "integration-test":
        raise RuntimeError("Runtime contract failed")


def wait_ready(server):
    for _ in range(60):
        if (
            docker(
                "exec",
                server,
                "pg_isready",
                "-h",
                "127.0.0.1",
                "-U",
                "postgres",
                check=False,
            ).returncode
            == 0
        ):
            return
        sleep(0.3)
    raise RuntimeError("Disposable P2 PostgreSQL not ready")


COMMERCIAL_DB = "ai_flower_commercial"


def query(server, sql, *, database=COMMERCIAL_DB):
    return (
        docker(
            "exec",
            "-i",
            server,
            "psql",
            "-XqAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            database,
            data=sql.encode(),
        )
        .stdout.decode()
        .strip()
    )


def run():
    server = "flower-w0841-" + uuid4().hex + "-demo"
    runtime, migrator = (secrets.token_hex(24) for _ in range(2))
    project, environment = (str(uuid4()) for _ in range(2))
    jwt, otp, legacy, proxy = (secrets.token_hex(24) for _ in range(4))
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/scratch",
        "PYTHONPATH": "/app",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PGHOSTADDR": "127.0.0.1",
        "APP_ENV": "commercial_live",
        "COMMERCIAL_DATA_MODE": "TEST",
        "COMMERCIAL_DEMO_READ_ONLY": "true",
        "JWT_EXPIRE_MINUTES": "30",
        "CORS_FRONTEND_ORIGINS": "https://p2-demo.example.invalid",
        "RAILWAY_ENVIRONMENT_NAME": "commercial-live",
        "MEDIA_ROOT": "/srv/ai-flower-commercial-media",
        "RAILWAY_VOLUME_MOUNT_PATH": "/srv/ai-flower-commercial-media",
        "DATABASE_URL": f"postgresql://flower_commercial_api:{runtime}@db.railway.internal/{COMMERCIAL_DB}",
        "JWT_SECRET": jwt,
        "DELIVERY_OTP_SECRET": otp,
        "DELIVERY_OTP_LEGACY_SECRET": legacy,
        "COMMERCIAL_PROXY_SECRET": proxy,
        "RAILWAY_PROJECT_ID": project,
        "FLOWER_COMMERCIAL_PROJECT_ID": project,
        "RAILWAY_ENVIRONMENT_ID": environment,
        "FLOWER_COMMERCIAL_ENVIRONMENT_ID": environment,
    }
    job = {
        **env,
        "RECOVERY_MODE": "true",
        "RAILWAY_SERVICE_NAME": "flower-commercial-migration",
        "COMMERCIAL_MIGRATION_DATABASE_URL": f"postgresql://flower_commercial_migrator:{migrator}@db.railway.internal/{COMMERCIAL_DB}",
    }

    def execute(values, *command):
        proof(server)
        launch = "import json,os,sys; values=json.loads(sys.stdin.readline()); os.execve(sys.executable,[sys.executable,*sys.argv[1:]],values)"
        return docker(
            "run",
            "--rm",
            "-i",
            "--pull",
            "never",
            "--network",
            "container:" + server,
            "--read-only",
            "--tmpfs",
            "/scratch:rw,nosuid,nodev,noexec,size=16m,mode=0700,uid=10001,gid=10001",
            "--tmpfs",
            "/srv/ai-flower-commercial-media:rw,nosuid,nodev,noexec,size=16m,mode=0750,uid=10001,gid=10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--memory",
            "512m",
            "--pids-limit",
            "75",
            "--cpus",
            "2",
            "--entrypoint",
            "python",
            API,
            "-B",
            "-c",
            launch,
            *command,
            data=(json.dumps(values) + "\n").encode(),
        ).stdout

    try:
        create(server, source=True)
        wait_ready(server)
        query(
            server,
            f"CREATE ROLE flower_commercial_migrator LOGIN PASSWORD '{migrator}';CREATE ROLE flower_commercial_api LOGIN PASSWORD '{runtime}';CREATE DATABASE {COMMERCIAL_DB} OWNER flower_commercial_migrator;",
            database="postgres",
        )
        query(server, "CREATE EXTENSION vector;")
        if not b"Commercial bootstrap verified" in execute(
            job, "-m", "app.railway_commercial", "bootstrap"
        ):
            raise RuntimeError("Runtime contract failed")
        manifest = json.loads(
            (ROOT / "backend/migrations/commercial_p2_manifest.json").read_text(
                encoding="utf-8"
            )
        )
        pinned = (
            "--baseline",
            manifest["baseline"],
            "--schema-revision",
            manifest["schema_revision"],
        )
        if not b"14/14 applied" in execute(
            job, "-m", "app.commercial_p2_migration", "up", *pinned
        ):
            raise RuntimeError("Runtime contract failed")
        if (
            not query(server, "SELECT count(*) FROM commercial_p2_migrations.applied")
            == "14"
        ):
            raise RuntimeError("Runtime contract failed")
        if not b"Commercial runtime schema verified" in execute(
            env, "-m", "app.railway_commercial", "check-schema"
        ):
            raise RuntimeError("Runtime contract failed")
        if (
            not query(
                server,
                "SELECT data_mode='TEST' AND to_regclass('public.w084_review_control') IS NULL\n                            AND to_regclass('public.payment_policy_rules') IS NULL FROM public.commercial_provenance",
            )
            == "t"
        ):
            raise RuntimeError("Runtime contract failed")
        smoke = """
import asyncio, json, os
from app.main import app, api_app, lifespan

async def smoke():
    async with lifespan(api_app):
        origin = b'https://p2-demo.example.invalid'
        headers = [(b'host', b'p2-demo.example.invalid'), (b'origin', origin), (b'x-academic-client-ip', b'192.0.2.55'), (b'x-commercial-proxy-key', os.environ['COMMERCIAL_PROXY_SECRET'].encode())]

        async def call(method, path):
            messages = []

            async def recv():
                return {'type': 'http.request', 'body': b'', 'more_body': False}

            async def send(message):
                messages.append(message)
            await app(dict(type='http', asgi={'version': '3.0', 'spec_version': '2.4'}, http_version='1.1', method=method, scheme='https', path=path, raw_path=path.encode(), query_string=b'', root_path='', client=('192.0.2.55', 43000), server=('p2-demo.example.invalid', 443), headers=headers), recv, send)
            if path.endswith('/payments/payos/webhook'):
                response_headers = dict(messages[0].get('headers', []))
                retry_after = response_headers.get(b'retry-after', b'')
                if not (messages[0]['status'] == 503 and retry_after.isdigit() and (int(retry_after) > 0)):
                    raise RuntimeError('Runtime contract failed')
            return (messages[0]['status'], json.loads(b''.join((m.get('body', b'') for m in messages[1:]))))
        if os.environ.get('RECOVERY_MODE') == 'true':
            if not (await call('GET', '/health'))[0] == 200:
                raise RuntimeError('Runtime contract failed')
            if not await call('GET', '/ready') == (503, {'status': 'recovery'}):
                raise RuntimeError('Runtime contract failed')
            if not (await call('POST', '/api/v1/payments/payos/webhook'))[0] == 503:
                raise RuntimeError('Runtime contract failed')
            return
        if not await call('GET', '/ready') == (200, {'status': 'ready'}):
            raise RuntimeError('Runtime contract failed')
        if not await call('GET', '/api/v1/storefront-mode') == (200, {'demo_read_only': True}):
            raise RuntimeError('Runtime contract failed')
        if not (await call('POST', '/api/v1/orders/checkout'))[0] == 403:
            raise RuntimeError('Runtime contract failed')
        if not (await call('POST', '/api/v1/payments/payos/webhook'))[0] == 503:
            raise RuntimeError('Runtime contract failed')
asyncio.run(smoke())
print('PASS candidate lifespan, ready, Demo Read-Only, checkout 403 and callback 503 against TEST P2 journal 14/14 without wallet overlay')
"""
        print(execute(env, "-c", smoke).decode().strip(), flush=True)
        execute({**env, "RECOVERY_MODE": "true"}, "-c", smoke)
        print(
            "PASS Recovery exact image: health 200, readiness 503 recovery, callback 503",
            flush=True,
        )
        # Default image UID, real socket and Docker health rather than ASGI-only.
        from w07_runtime_contract import healthy_container

        for recovery in (True, False):
            api = "w07-ci04-p2-api-" + uuid4().hex
            process = None
            try:
                values = {**env, "RECOVERY_MODE": "true" if recovery else "false"}
                launch = "import json,os,sys; e=json.loads(sys.stdin.readline()); os.execve(sys.executable,[sys.executable,'-m','uvicorn','app.main:app','--host','0.0.0.0','--port','8000','--no-access-log'],e)"
                process = subprocess.Popen(
                    [
                        "docker",
                        "run",
                        "-i",
                        "--name",
                        api,
                        "--pull",
                        "never",
                        "--network",
                        "container:" + server,
                        "--read-only",
                        "--cap-drop",
                        "ALL",
                        "--security-opt",
                        "no-new-privileges",
                        "--health-interval",
                        "1s",
                        "--health-start-period",
                        "1s",
                        "--health-start-interval",
                        "1s",
                        "--memory",
                        "512m",
                        "--cpus",
                        "2",
                        "--pids-limit",
                        "75",
                        "--tmpfs",
                        "/scratch:rw,nosuid,nodev,size=16m,mode=0700,uid=10001,gid=10001",
                        "--tmpfs",
                        "/srv/ai-flower-commercial-media:rw,nosuid,nodev,size=16m,mode=0750,uid=10001,gid=10001",
                        "--entrypoint",
                        "python",
                        API,
                        "-B",
                        "-c",
                        launch,
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                process.stdin.write((json.dumps(values) + "\n").encode())
                process.stdin.close()
                for _ in range(30):
                    if docker("inspect", api, check=False).returncode == 0:
                        break
                    if process.poll() is not None:
                        raise RuntimeError(
                            "Attached TEST API launcher exited before container creation"
                        )
                    sleep(0.1)
                try:
                    healthy_container(api)
                except ValueError:
                    state = json.loads(docker("inspect", api).stdout)[0]["State"]
                    print(
                        "SAFE health diagnostic "
                        + json.dumps(
                            {
                                "running": state["Running"],
                                "health": state.get("Health", {}).get("Status"),
                                "exit_codes": [
                                    row["ExitCode"]
                                    for row in state.get("Health", {}).get("Log", [])
                                ],
                            }
                        ),
                        flush=True,
                    )
                    probe = """import http.client,json
try:
 c=http.client.HTTPConnection('127.0.0.1',8000,timeout=2); c.request('GET','/health',headers={'Host':'healthcheck.railway.app'}); r=c.getresponse()
 print(json.dumps({'http':r.status,'keys':list(json.loads(r.read()).keys())})); c.close()
except Exception as error: print(type(error).__name__)
"""
                    print(
                        docker("exec", api, "python", "-c", probe, check=False)
                        .stdout.decode()
                        .strip(),
                        flush=True,
                    )
                    raise
                uid = docker("exec", api, "id", "-u").stdout.strip()
                if uid != b"10001":
                    raise RuntimeError("Actual runtime UID is not 10001")
                check = """import http.client,json
c=http.client.HTTPConnection('127.0.0.1',8000,timeout=3)
c.request('GET','/ready',headers={'Host':'healthcheck.railway.app'})
r=c.getresponse(); print(json.dumps({'http':r.status,'data':json.loads(r.read())})); c.close()
"""
                ready = json.loads(docker("exec", api, "python", "-c", check).stdout)
                if ready["http"] != (503 if recovery else 200):
                    raise RuntimeError("Real readiness mismatch")
                if not recovery:
                    docker("stop", "-t", "2", server)
                    ready = json.loads(
                        docker("exec", api, "python", "-c", check).stdout
                    )
                    if ready["http"] != 503 or ready["data"] != {
                        "status": "unavailable"
                    }:
                        raise RuntimeError("Database outage did not close readiness")
                    docker(
                        "exec", api, "python", "/usr/local/bin/aiflower-healthcheck.py"
                    )
                    healthy_container(api)
                docker("stop", "-t", "8", api)
                state = json.loads(docker("inspect", api).stdout)[0]["State"]
                if state["Running"] or state["ExitCode"] != 0:
                    raise RuntimeError("Backend graceful shutdown failed")
            finally:
                docker("rm", "-f", api, check=False)
                if process is not None:
                    process.wait(timeout=15)
        print(
            "PASS default UID10001, actual Docker liveness, Recovery readiness, DB-outage readiness503/liveness200 and shutdown",
            flush=True,
        )
    finally:
        docker("stop", "-t", "2", server, check=False)


if __name__ == "__main__":
    run()
    import sys

    Path(sys.argv[1], "p2-contract.json").write_text(
        json.dumps(
            {
                "status": "PASS",
                "subject": export_identity(API, os.environ["GITHUB_SHA"]),
                "context": run_context(),
                "p2_steps": 14,
                "wallet_overlay": False,
                "demo_write_denied": True,
                "recovery_callback_retry": True,
                "recovery_mode": True,
                "health_readiness": True,
                "default_uid": 10001,
                "docker_liveness": True,
                "db_outage_readiness_closed": True,
                "socket_recovery": True,
                "graceful_shutdown": True,
            },
            indent=2,
        )
        + "\n"
    )
