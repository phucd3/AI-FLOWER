"""Disposable PostgreSQL and Caddy browser integration; providers are stubbed."""

import json
import hashlib
import os
from pathlib import Path
import secrets
import string
import subprocess
import tempfile
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[3]
ORIGIN = "https://pilot.flower.test"
DB = "ai_flower_commercial"
MEMBERS = ("CUSTOMER", "SELLER", "DRIVER", "ADMIN")


def main():
    suffix = uuid4().hex[:10]
    network, edge, pg, api, web, media = [f"flower-pilot-{suffix}-{name}" for name in ("test", "edge", "db", "api", "web", "media")]
    migrator, runtime = (secrets.token_hex(24) for _ in range(2))
    passwords = {role: secrets.token_hex(16) for role in MEMBERS}
    passwords["ADMIN"] = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(48))
    api_image = os.getenv("COMMERCIAL_TEST_API_IMAGE", "ai-flower-commercial-api:blockers")
    web_image = os.getenv("COMMERCIAL_TEST_WEB_IMAGE", "ai-flower-commercial-web:blockers")

    def docker(*args, values=None, data=None, check=True):
        result = subprocess.run(["docker", *args], input=data, capture_output=True,
                                env={**os.environ, **(values or {})}, timeout=90)
        if check and result.returncode:
            # Keep configuration and provider inputs out of diagnostics.
            if not values:
                raise RuntimeError(result.stderr.decode(errors="replace").strip() or f"Docker {args[0]} failed")
            raise RuntimeError(f"Docker {args[0]} failed")
        return result

    def container(name, image, *command, values=None, flags=(), network_name=network, check=True):
        values = values or {}
        environment = [flag for key in values for flag in ("--env", key)]
        return docker("run", "--rm", "--pull", "never", "--network", network_name, "--name", name,
                      *environment, *flags, image, *command, values=values, check=check)

    env = {
        "APP_ENV": "commercial_live", "COMMERCIAL_DATA_MODE": "TEST", "RAILWAY_ENVIRONMENT_NAME": "commercial-live",
        "DATABASE_URL": f"postgresql://flower_commercial_api:{runtime}@db.railway.internal/{DB}",
        "CORS_FRONTEND_ORIGINS": ORIGIN, "JWT_EXPIRE_MINUTES": "30",
        "MEDIA_ROOT": "/srv/ai-flower-commercial-media", "RAILWAY_VOLUME_MOUNT_PATH": "/srv/ai-flower-commercial-media",
        "PUBLIC_REGISTRATION_ENABLED": "true", "EMAIL_PROVIDER": "resend", "EMAIL_FROM": "qa@example.org",
        "RESEND_API_KEY": "fixture-only", "SOCIAL_GOOGLE_ENABLED": "true", "SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED": "true",
        "SOCIAL_GOOGLE_CLIENT_ID": "fixture.apps.googleusercontent.com", "SOCIAL_GOOGLE_CLIENT_SECRET": "fixture-only",
        "SOCIAL_GOOGLE_REDIRECT_ORIGIN": ORIGIN, "COMMERCIAL_TERMS_VERSION": "pilot-fixture-v1",
        "COMMERCIAL_TERMS_URL": ORIGIN + "/terms",
        **{f"FIXTURE_{role}_PASSWORD": password for role, password in passwords.items()},
    }
    for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET", "COMMERCIAL_PROXY_SECRET"):
        env[key] = secrets.token_hex(24)
    for scope in ("PROJECT", "ENVIRONMENT"):
        env[f"RAILWAY_{scope}_ID"] = env[f"FLOWER_COMMERCIAL_{scope}_ID"] = str(uuid4())
    jobs = {**env, "RAILWAY_SERVICE_NAME": "flower-commercial-migration",
            "COMMERCIAL_MIGRATION_DATABASE_URL": f"postgresql://flower_commercial_migrator:{migrator}@db.railway.internal/{DB}"}
    env.update(COMMERCIAL_CHECKOUT_ENABLED="true", COMMERCIAL_PILOT_CUSTOMER_IDS="[5]",
               COMMERCIAL_PILOT_TOTAL_VND="1000000", COMMERCIAL_PILOT_CUSTOMER_DAILY_VND="500000",
               DELIVERY_CALENDAR_ENABLED="true", ROAD_DISTANCE_PROVIDER="vietmap", VIETMAP_API_KEY="fixture-only")
    fixture_dir = ROOT / "backend/tests/integration"
    fixture = ("--mount", f"type=bind,source={fixture_dir},target=/fixtures,readonly")

    docker("network", "create", "--internal", network)
    try:
        docker("network", "create", edge)
        docker("volume", "create", media)
        container(pg, "pgvector/pgvector:0.8.7-pg16-trixie", flags=(
            "-d", "--network-alias", "db.railway.internal", "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid",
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
        preflight = container(f"{pg}-preflight", api_image, "python", "-m", "app.railway_commercial", "preflight", values=jobs)
        assert b"Commercial migration preflight verified" in preflight.stdout
        assert docker(*psql, "-d", DB, data=b"SELECT count(*) FROM pg_tables WHERE schemaname='public';").stdout.strip() == b"0"
        for i in range(2):
            job = container(f"{pg}-job-{i}", api_image, "python", "-m", "app.railway_commercial", values=jobs)
            assert b"Commercial bootstrap verified" in job.stdout
        assert docker(*psql, "-d", DB, data=b"SELECT data_mode FROM commercial_provenance;").stdout.strip() == b"TEST"
        relabel = container(f"{pg}-relabel", api_image, "python", "-m", "app.railway_commercial",
                            values={**jobs, "COMMERCIAL_DATA_MODE": "LIVE", "PUBLIC_REGISTRATION_ENABLED": "false",
                                    "SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED": "false"}, check=False)
        assert relabel.returncode and b"cannot be relabeled" in relabel.stderr
        print("PASS PostgreSQL 16 commercial migrations twice and TEST provenance", flush=True)
        container(f"{api}-fixtures", api_image, "python", "-c", 'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["seed"]()',
                  values=env, flags=fixture)
        admin = {**jobs, "COMMERCIAL_INITIAL_ADMIN_EMAIL": "admin@example.org", "COMMERCIAL_INITIAL_ADMIN_PASSWORD": passwords["ADMIN"]}
        args = ("python", "-m", "app.railway_commercial", "provision-first-admin")
        assert b"Commercial Admin provisioned" in container(f"{api}-admin", api_image, *args, values=admin).stdout
        repeated_admin = container(f"{api}-admin-repeat", api_image, *args, values=admin, check=False)
        assert repeated_admin.returncode and b"already provisioned" in repeated_admin.stderr
        command = ('import runpy, uvicorn; runpy.run_path("/fixtures/commercial_release_fixture.py")["install"](); '
                   'uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=False, access_log=False)')
        def start_api():
            container(api, api_image, "python", "-c", command, values=env, flags=("-d", "--network-alias", "api", "--mount",
                      f"type=volume,source={media},target=/srv/ai-flower-commercial-media", *fixture))
            for _ in range(35):
                probe = docker("exec", api, "python", "-c", "from urllib.request import urlopen,Request; "
                               "print(urlopen(Request('http://127.0.0.1:8000/ready',headers={'Host':'healthcheck.railway.app'}),timeout=1).status)", check=False)
                if not probe.returncode and probe.stdout.strip() == b"200":
                    return
                time.sleep(.5)
            logs = docker("logs", api, check=False)
            raise RuntimeError((logs.stderr + logs.stdout).decode(errors="replace")[-3000:])

        start_api()
        print("PASS production-shape commercial startup with private role, provenance and media mount", flush=True)

        with tempfile.TemporaryDirectory(prefix="flower-commercial-caddy-") as tmp:
            caddy = Path(tmp) / "Caddyfile"
            cfg = (ROOT / "frontend/Caddyfile").read_text().replace("auto_https off", "auto_https disable_redirects", 1)
            caddy.write_text(cfg.replace("http://:{$PORT:8080} {", f"{ORIGIN}:443 {{\n\ttls internal", 1), encoding="utf-8")
            container(web, web_image, values={"BACKEND_UPSTREAM": "http://api:8000", "COMMERCIAL_PROXY_SECRET": env["COMMERCIAL_PROXY_SECRET"]},
                      flags=("-d", "-p", "127.0.0.1::443", "--mount", f"type=bind,source={caddy},target=/etc/caddy/Caddyfile,readonly"),
                      network_name=edge)
            docker("network", "connect", network, web)
            port = docker("port", web, "443/tcp").stdout.decode().strip().rsplit(":", 1)[1]
            browser = os.getenv("BROWSER_EXECUTABLE", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            subprocess.run(["node", str(ROOT / "frontend/e2e/commercial-release.mjs"), port, api, browser],
                           input=json.dumps(passwords), text=True, check=True, timeout=120)
        recorded = docker(*psql, "-d", DB, data=b"SELECT data_mode || ':' || source FROM commercial_order_origin;").stdout.strip()
        assert recorded == b"TEST:TEST"
        denied = docker(*psql, "-d", DB, data=b"SET ROLE flower_commercial_api; UPDATE commercial_order_origin SET source='LIVE_CUSTOMER';",
                         check=False)
        assert denied.returncode and b"permission denied" in denied.stderr
        print("PASS order provenance is immutable to the runtime and TEST remains TEST", flush=True)
        photo = docker(*psql, "-d", DB, data=b"SELECT file_path FROM delivery_photos ORDER BY id LIMIT 1;").stdout.decode().strip()
        assert photo.startswith("/srv/ai-flower-commercial-media/")
        before = hashlib.sha256(docker("exec", api, "cat", photo).stdout).digest()
        docker("stop", "-t", "2", api)
        start_api()
        assert hashlib.sha256(docker("exec", api, "cat", photo).stdout).digest() == before
        print("PASS media evidence bytes and database records survive Backend replacement", flush=True)
        proof = container(f"{api}-exposure", api_image, "python", "-c",
                          'import runpy; runpy.run_path("/fixtures/commercial_release_fixture.py")["prove_exposure"]()',
                          values=env, flags=fixture)
        print(proof.stdout.decode().strip())
    finally:
        for name in (web, api, pg):
            docker("stop", "-t", "2", name, check=False)
        docker("network", "rm", network, check=False)
        docker("network", "rm", edge, check=False)
        docker("volume", "rm", media, check=False)


if __name__ == "__main__":
    main()
