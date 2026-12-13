"""Test the Academic profile through real HTTPS, Caddy and disposable PostgreSQL."""

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from run_disposable import IMAGE, local_docker, wait_for_db
from browser_transport_readiness import wait_browser_transport


SOURCE = Path(__file__).resolve().parents[3]
DATABASE = "ai_flower_academic_demo"
ORIGIN = "https://www.academic.test"


def startup_failure_summary(data):
    """Only allowlisted categories, never raw provider/configuration values."""
    body = data.decode('utf-8', errors='replace')
    classes = sorted(set(re.findall(
        r'\b(RuntimeError|ValueError|PermissionError|ImportError|ModuleNotFoundError|TimeoutError|OSError):', body
    )))
    return {'error_classes': classes,
            'schema_not_ready': 'RuntimeError: Database schema is not ready; missing ' in body}


def owned_test_resource_names(run, kind, suffix):
    if kind not in {'container', 'network'} or not re.fullmatch('[a-f0-9]{10}', suffix):
        raise ValueError('Unknown TEST resource scope')
    prefix = 'academic-rc-' + suffix
    command, field = (('ps', '-a'), '{{.Names}}') if kind == 'container' else (('network', 'ls'), '{{.Name}}')
    result = run(*command, '--filter', 'label=ai-flower.integration-run=' + suffix,
                 '--format', field, capture=True)
    if result.returncode:
        raise RuntimeError('Cannot verify Academic TEST resource cleanup')
    names = result.stdout.decode('utf-8').splitlines()
    if any(not item.startswith(prefix) for item in names):
        raise RuntimeError('Unexpected labelled TEST resource namespace')
    return set(names)


def owns_test_resource(run, kind, name, suffix):
    if not name.startswith('academic-rc-' + suffix):
        raise ValueError('Resource name is outside this Academic TEST run')
    return name in owned_test_resource_names(run, kind, suffix)


def main():
    onboarding = sys.argv[1:] == ['--onboarding']
    social = sys.argv[1:] == ['--social']
    if sys.argv[1:] and not (social or onboarding):
        raise SystemExit('Use --social or --onboarding')
    docker = local_docker()
    suffix = uuid4().hex[:10]
    network = f"academic-rc-{suffix}"
    edge = network + "-edge"
    db, api, web, previous = [f"{network}-{service}" for service in ("db", "api", "web", "previous")]
    browser = os.environ.get("BROWSER_EXECUTABLE", "")
    if not browser and os.name == "nt":
        browser = str(Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
    if not shutil.which("node"):
        raise SystemExit("Node is required")
    migrator_password, api_password = (secrets.token_hex(32) for _ in range(2))
    identities = {scope: str(uuid4()) for scope in ("PROJECT", "ENVIRONMENT")}
    passwords = {role: secrets.token_hex(32) for role in ("customer", "seller", "driver", "admin")}
    runtime = {
        "APP_ENV": "academic_demo", "JWT_EXPIRE_MINUTES": "30", "CORS_FRONTEND_ORIGINS": ORIGIN,
        "ROAD_DISTANCE_PROVIDER": "simulated_demo", "RAILWAY_ENVIRONMENT_NAME": "academic-demo",
        "DATABASE_URL": f"postgresql://flower_academic_api:{api_password}@db.railway.internal/{DATABASE}",
        "PYTHONDONTWRITEBYTECODE": "1", "MEDIA_ROOT": "/tmp/academic-media",
    }
    for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET", "ACADEMIC_PROXY_SECRET"):
        runtime[key] = secrets.token_hex(32)
    if social or onboarding:
        runtime.update(SOCIAL_GOOGLE_ENABLED='true', SOCIAL_GOOGLE_SIGNUP_ENABLED='true',
                       SOCIAL_GOOGLE_REDIRECT_ORIGIN=ORIGIN,
                       SOCIAL_GOOGLE_SIGNUP_ALLOWLIST=json.dumps([
                           'SOCIAL-CUSTOMER@gmail.com', 'unverified@example.com',
                           'external@example.com', 'academic-customer@example.com',
                       ]),
                       SOCIAL_GOOGLE_CLIENT_ID='isolated-browser-fixture.apps.googleusercontent.com',
                       SOCIAL_GOOGLE_CLIENT_SECRET=secrets.token_hex(32), SOCIAL_FACEBOOK_ENABLED='true',
                       SOCIAL_FACEBOOK_APP_ID='12345678900', SOCIAL_FACEBOOK_APP_SECRET=secrets.token_hex(32))
    if onboarding:
        runtime.update(SOCIAL_FACEBOOK_ENABLED='false', SOCIAL_GOOGLE_SIGNUP_ENABLED='false',
                       SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED='true', PUBLIC_REGISTRATION_ENABLED='true',
                       PUBLIC_REGISTRATION_OTP_DAILY_LIMIT='10', OTP_RESEND_SECONDS='30',
                       EMAIL_PROVIDER='resend', EMAIL_FROM='qa@fixture.example.com',
                       RESEND_API_KEY=secrets.token_hex(32))
        for role, password in passwords.items():
            runtime[f'ONBOARDING_FIXTURE_{role.upper()}'] = password
    jobs = {**runtime,
            "ACADEMIC_MIGRATION_DATABASE_URL": f"postgresql://flower_academic_migrator:{migrator_password}@db.railway.internal/{DATABASE}",
            "ACADEMIC_SEED_EMAIL_DOMAIN": "example.com"}
    for scope, identity in identities.items():
        jobs[f"RAILWAY_{scope}_ID"] = jobs[f"ACADEMIC_RAILWAY_{scope}_ID"] = identity
    jobs.update({f"ACADEMIC_SEED_{role.upper()}_PASSWORD": password for role, password in passwords.items()})

    def run(*args, values=None, capture=False, data=None, check=True):
        return subprocess.run([docker, *args], env={**os.environ, **(values or {})}, input=data,
                              capture_output=capture, check=check, timeout=125)

    def container(name, image, *command, values=None, mount=None, detached=False, extra=()):
        # Keep a failed API until diagnostics are collected; cleanup below
        # removes only this run's exact disposable container name.
        args = ["run", *(() if name == api else ("--rm",)), "--pull", "never",
                "--label", f"ai-flower.integration-run={suffix}",
                "--network", edge if name == web else network]
        if mount:
            host, destination = mount
            args += ["--mount", f"type=bind,source={host},target={destination},readonly"]
        for name_of_variable in (values or {}):
            args += ["--env", name_of_variable]
        args += ["--name", name, *extra]
        if detached:
            args.append("-d")
        return run(*args, image, *command, values=values, capture=detached)

    api_image = os.environ.get("ACADEMIC_TEST_API_IMAGE", "ai-flower-academic-rc-20261124-4-api:local")
    web_image = os.environ.get("ACADEMIC_TEST_WEB_IMAGE", "ai-flower-academic-rc-20261124-4-web:local")
    def owned(kind, name):
        return owns_test_resource(run, kind, name, suffix)

    try:
        run("network", "create", "--internal", "--label", f"ai-flower.integration-run={suffix}", network, capture=True)
        run("network", "create", "--label", f"ai-flower.integration-run={suffix}", edge, capture=True)
        container(db, IMAGE, values={"POSTGRES_PASSWORD": secrets.token_hex(32)}, detached=True,
                  extra=("--network-alias", "db.railway.internal", "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid"))
        wait_for_db([docker, "exec", db], "postgres")
        psql = ("exec", "-i", db, "psql", "-U", "postgres", "-Xq", "-v", "ON_ERROR_STOP=1")
        run(*psql, data=f"""
            CREATE ROLE flower_academic_migrator LOGIN PASSWORD '{migrator_password}';
            CREATE ROLE flower_academic_api LOGIN PASSWORD '{api_password}';
            CREATE DATABASE {DATABASE} OWNER flower_academic_migrator;
        """.encode())
        run(*psql, "-d", DATABASE, data=b"CREATE EXTENSION vector;")
        actions = ['bootstrap', 'bootstrap', 'seed'] + (['migrate-social-auth', 'migrate-social-auth'] if social else [])
        if onboarding:
            actions += ['migrate-onboarding', 'migrate-onboarding']
        for action in actions:
            container(f"{network}-{action}", api_image, "python", "-m", "app.railway_academic", action,
                      values=jobs)
        crm_count = run(*psql, "-d", DATABASE, "-At", capture=True,
                        data=b"SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'crm_%';").stdout.strip()
        if crm_count != b"0":
            raise RuntimeError("Academic bootstrap unexpectedly installed Commercial CRM tables")
        command = ('python', '-m', 'uvicorn', 'app.main:app', '--host', '0.0.0.0', '--port', '8000',
                   '--no-proxy-headers', '--no-access-log')
        fixture = None
        if social:
            fixture = (Path(__file__).with_name('social_provider_fixture.py').resolve(), '/tmp/oauth_fixture.py')
            command = ('python', '-c', 'import runpy, uvicorn; runpy.run_path("/tmp/oauth_fixture.py"); '
                       'uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=False, access_log=False)')
        if onboarding:
            fixture = (Path(__file__).parent.resolve(), '/tmp/academic-fixture')
            command = ('python', '-c', 'import runpy, uvicorn; '
                       'runpy.run_path("/tmp/academic-fixture/social_provider_fixture.py"); '
                       'runpy.run_path("/tmp/academic-fixture/onboarding_fixture.py")["install"](); '
                       'uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=False, access_log=False)')
        container(api, api_image, *command, values=runtime, mount=fixture, detached=True, extra=('--network-alias', 'api'))
        for _ in range(30):
            result = run("exec", api, "python", "-c", "from urllib.request import Request, urlopen;"
                         "print(urlopen(Request('http://127.0.0.1:8000/ready', headers={'Host':'healthcheck.railway.app'}),timeout=1).status)",
                         check=False, capture=True)
            if result.returncode == 0 and result.stdout.strip() == b"200":
                break
            time.sleep(0.5)
        else:
            logs = run("logs", api, check=False, capture=True)
            print(json.dumps(startup_failure_summary(logs.stdout + logs.stderr)), flush=True)
            raise RuntimeError("Academic PostgreSQL readiness did not pass")
        print("PASS Academic bootstrap repeat, synthetic seed, restricted role and readiness", flush=True)

        # Exercise the startup validator using the actual restricted runtime
        # role. Neither this validator nor the profile fix may create CRM DDL.
        schema_probe = "from app import main; from app.schema_upgrade import verify_schema_ready; verify_schema_ready()"
        run("exec", api, "python", "-c", schema_probe, capture=True)
        commercial_probe = schema_probe.replace("verify_schema_ready()", "main.settings.app_env='commercial_live'; verify_schema_ready()")
        rejected = run("exec", api, "python", "-c", commercial_probe, capture=True, check=False)
        if not rejected.returncode or b"table crm_" not in rejected.stderr:
            raise RuntimeError("Commercial schema validation did not require its CRM tables")
        renamed = False
        try:
            run(*psql, "-d", DATABASE, data=b"ALTER TABLE public.users RENAME COLUMN full_name TO academic_fixture_missing_name;")
            renamed = True
            rejected = run("exec", api, "python", "-c", schema_probe, capture=True, check=False)
            if not rejected.returncode or b"column users.full_name" not in rejected.stderr:
                raise RuntimeError("Academic schema validation accepted a missing core column")
        finally:
            if renamed:
                run(*psql, "-d", DATABASE, data=b"ALTER TABLE public.users RENAME COLUMN academic_fixture_missing_name TO full_name;")
        run("exec", api, "python", "-c", schema_probe, capture=True)
        print("PASS Academic startup without CRM, Commercial CRM denial, missing core column denial and restored core schema", flush=True)

        if onboarding:
            run("exec", api, "python", "-c", 'import runpy; runpy.run_path("/tmp/academic-fixture/onboarding_fixture.py", run_name="__main__")')

        caddy_path = SOURCE / "frontend/Caddyfile"
        with tempfile.TemporaryDirectory(prefix="flower-academic-caddy-") as temp:
            test_caddy = Path(temp) / "Caddyfile"
            config = caddy_path.read_text().replace("auto_https off", "auto_https disable_redirects", 1)
            site = "http://:{$PORT:8080} {"
            if config.count(site) != 1:
                raise ValueError("Unexpected Caddy test target")
            config += '\nhttp://:8080 {\n handle /frontend-health {\n respond "ok" 200\n }\n respond "TEST maintenance" 503\n}\n'
            test_caddy.write_text(config.replace(site, "https://www.academic.test:443 {\n\ttls internal", 1),
                                  encoding="utf-8")
            container(web, web_image, values={
                "BACKEND_UPSTREAM": "http://api:8000", "ACADEMIC_PROXY_SECRET": runtime["ACADEMIC_PROXY_SECRET"],
            }, detached=True,
                extra=("-p", "127.0.0.1::443", "--mount", f"type=bind,source={test_caddy},target=/etc/caddy/Caddyfile,readonly"))
            run("network", "connect", network, web, capture=True)
            port = run("port", web, "443/tcp", capture=True).stdout.decode().strip().rsplit(":", 1)[1]
            wait_browser_transport(ORIGIN, port)
            try:
                if onboarding:
                    subprocess.run(['node', str(SOURCE / 'frontend/e2e/onboarding.mjs'), port, browser],
                                   input=json.dumps(passwords), text=True, check=True, timeout=100)
                else:
                    subprocess.run(['node', str(SOURCE / 'frontend/e2e/social-login.mjs'), port, browser, str(social).lower()],
                                   input=json.dumps(passwords), text=True, check=True, timeout=145)
                screenshots = os.environ.get("ACADEMIC_AI_SCREENSHOTS")
                if screenshots:
                    subprocess.run(["node", str(SOURCE / "frontend/e2e/academic-ai.mjs"), port, browser, screenshots],
                                   input=json.dumps(passwords), text=True, check=True, timeout=100)
                subprocess.run(["node", str(SOURCE / "frontend/e2e/academic-public.mjs"), port, browser],
                               input=json.dumps(passwords), text=True, check=True, timeout=145)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                run('inspect', '--format', '{{.State.Status}}', web, api, check=False)
                raise
            if social:
                logs = run('logs', web, capture=True)
                if runtime['ACADEMIC_PROXY_SECRET'].encode() in logs.stderr + logs.stdout:
                    raise RuntimeError('Caddy emitted a proxy credential')
        archive = run("exec", db, "pg_dump", "-U", "postgres", "-Fc", "--no-owner", "--no-acl", DATABASE, capture=True).stdout
        restore = DATABASE + "_restore"
        run("exec", db, "createdb", "-U", "postgres", restore)
        run("exec", "-i", db, "pg_restore", "-U", "postgres", "-d", restore, "--single-transaction",
            "--exit-on-error", "--no-owner", "--no-acl", data=archive)
        summary = b"SELECT version, seeded, (SELECT count(*) FROM payments WHERE method = 'DEMO') FROM academic_schema_version;"
        original = run(*psql, "-d", DATABASE, "-At", data=summary, capture=True).stdout.strip()
        copied = run(*psql, "-d", restore, "-At", data=summary, capture=True).stdout.strip()
        if original != copied or not original.endswith(b"|t|3"):
            raise RuntimeError("Academic logical restore failed invariant checks")
        print("PASS Academic logical PostgreSQL backup and restore with three synthetic payment records", flush=True)
        rollback_image = os.environ.get("ACADEMIC_TEST_ROLLBACK_API_IMAGE")
        if onboarding and rollback_image:
            previous_env = {key: value for key, value in runtime.items()
                            if not key.startswith(("PUBLIC_REGISTRATION_", "ONBOARDING_FIXTURE_"))
                            and key != "SOCIAL_GOOGLE_PUBLIC_SIGNUP_ENABLED"}
            container(previous, rollback_image, 'python', '-m', 'uvicorn', 'app.main:app',
                      '--host', '0.0.0.0', '--port', '8000', '--no-proxy-headers', '--no-access-log',
                      values=previous_env, detached=True)
            for _ in range(30):
                probe = run("exec", previous, "python", "-c", "from urllib.request import Request, urlopen;"
                            "print(urlopen(Request('http://127.0.0.1:8000/ready', headers={'Host':'healthcheck.railway.app'}),timeout=1).status)",
                            check=False, capture=True)
                if probe.returncode == 0 and probe.stdout.strip() == b"200":
                    print("PASS baseline image starts on the migrated PostgreSQL without dropping onboarding or OAuth data", flush=True)
                    break
                time.sleep(.5)
            else:
                run("logs", previous, check=False)
                raise RuntimeError("Baseline rollback readiness failed")
    finally:
        for name in (web, api, previous, db):
            if owned('container', name):
                run("stop", name, check=False, capture=True)
        if owned('container', api):
            run("rm", api, check=False, capture=True)
        for name in (network, edge):
            for _ in range(5):
                if not owned('network', name):
                    break
                run("network", "rm", name, check=False, capture=True)
                time.sleep(.2)
        if owned_test_resource_names(run, 'container', suffix) or owned_test_resource_names(run, 'network', suffix):
            raise RuntimeError("Academic TEST cleanup incomplete; inspect only this run's labelled resources")


if __name__ == "__main__":
    main()
