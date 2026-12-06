"""Local-only health/volume failure matrix for the selected immutable images."""

import json
import base64
import shlex
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from w07_evidence import observe_pair, run_context, require
from w07_runtime_contract import command

MOUNT = "/srv/ai-flower-media"
MEDIA = MOUNT + "/delivery_photos/commercial-live"
LIMITS = (
    "--pull",
    "never",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges",
    "--memory",
    "256m",
    "--cpus",
    "1",
    "--pids-limit",
    "60",
)
ROLLBACK_REFERENCE = "ghcr.io/phucd3/ai-flower-demo-backend@sha256:42cf8e375fa2a692ecdeb6b4a4a639bb29f5fd5c6ce6850407b42600b4c8f5aa"
ROLLBACK_REVISION = "31ee38d2cf8c5c9151dc916b3aeb0d61890e36b0"
ROLLBACK_CONFIG = (
    "sha256:cc3f666859ac02fe27d388adfbeba25c2fbd883dcca19469239016a74ae9395c"
)


def health_state(name):
    state = json.loads(command("inspect", name))[0]["State"]
    return state.get("Health", {}).get("Status") if state["Running"] else "stopped"


def wait_state(name, expected):
    for _ in range(32):
        if health_state(name) == expected:
            return
        time.sleep(0.25)
    state = json.loads(command("inspect", name))[0]["State"]
    codes = [row["ExitCode"] for row in state.get("Health", {}).get("Log", [])]
    raise ValueError(
        f"Unexpected Docker health state: expected={expected}, actual={health_state(name)}, exit_codes={codes}"
    )


def caddy_command(config, *, wrapped=False, port="8081"):
    encoded = base64.b64encode(config.encode()).decode()
    prefix = (
        "umask 077; printf %s "
        + encoded
        + " | base64 -d > /tmp/health-fixture.caddy; export PORT="
        + shlex.quote(port)
        + "; "
    )
    launch = "caddy run --config /tmp/health-fixture.caddy --adapter caddyfile"
    return prefix + (launch + " & wait" if wrapped else "exec " + launch)


def health_matrix(api, web):
    results = []
    fixture_root = Path(__file__).resolve().parent / "w07_contract"
    for kind in ("backend", "frontend"):
        for case in (
            "ok",
            "404",
            "500",
            "redirect",
            "badbody",
            "truncated",
            "incomplete-json-frame",
            "timeout",
            "wrong-port",
            "slow-start",
        ):
            print("Health fixture " + kind + "/" + case, flush=True)
            server, probe = ("w07-ci04-health-" + uuid4().hex for _ in range(2))
            serving_port = 8001 if kind == "backend" and case == "wrong-port" else 8000
            try:
                command(
                    "run",
                    "-d",
                    "--name",
                    server,
                    "--network",
                    "none",
                    *LIMITS,
                    "--read-only",
                    "--health-interval",
                    "1s",
                    "--health-retries",
                    "1",
                    "--health-start-period",
                    "8s" if case == "slow-start" else "1ms",
                    "--health-start-interval",
                    "1s",
                    "--mount",
                    f"type=bind,source={fixture_root},target=/fixture,readonly",
                    "-e",
                    f"HEALTH_PORT={serving_port}",
                    "-e",
                    f"HEALTH_CASE={case}",
                    "-e",
                    "HEALTH_START_DELAY=" + ("5" if case == "slow-start" else "0"),
                    "--entrypoint",
                    "python",
                    api,
                    "-B",
                    "/fixture/health_server.py",
                )
                if kind == "backend":
                    probe = server
                    # Same exact Docker health command, run after fixture readiness.
                    check = ["python", "/usr/local/bin/aiflower-healthcheck.py"]
                else:
                    command(
                        "run",
                        "-d",
                        "--name",
                        probe,
                        "--network",
                        "container:" + server,
                        *LIMITS,
                        "--health-interval",
                        "1s",
                        "--health-retries",
                        "1",
                        "--health-start-period",
                        "8s" if case == "slow-start" else "1ms",
                        "--health-start-interval",
                        "1s",
                        "-e",
                        "PORT=8080",
                        "--entrypoint",
                        "sh",
                        web,
                        "-ec",
                        caddy_command(
                            "{\n admin off\n auto_https off\n}\nhttp://:"
                            + ("8082" if case == "wrong-port" else "8081")
                            + " {\n reverse_proxy 127.0.0.1:8000\n}\n"
                        ),
                    )
                    check = ["/usr/local/bin/aiflower-frontend-healthcheck"]
                time.sleep(0.4)
                started = time.monotonic()
                result = subprocess.run(
                    ["docker", "exec", probe, *check], capture_output=True, timeout=5
                )
                elapsed = time.monotonic() - started
                expect_success = case == "ok"
                require(
                    (result.returncode == 0) == expect_success,
                    "Incorrect health decision " + kind + "/" + case,
                )
                if case == "slow-start":
                    require(
                        health_state(probe) == "starting",
                        "Slow start bypassed start-period",
                    )
                    wait_state(probe, "healthy")
                    command("exec", probe, *check)
                else:
                    wait_state(probe, "healthy" if expect_success else "unhealthy")
                if case == "timeout":
                    require(elapsed < 4, "Probe timeout is not bounded")
                redirects = None
                if case == "redirect":
                    read_count = (
                        """import http.client,json
c=http.client.HTTPConnection('127.0.0.1',%d,timeout=2); c.request('GET','/redirect-hit-count',headers={'Host':'healthcheck.railway.app'})
r=c.getresponse(); print(r.read().decode()); c.close()
"""
                        % serving_port
                    )
                    redirects = json.loads(
                        command("exec", server, "python", "-c", read_count)
                    )["count"]
                    require(redirects == 0, "Health probe followed a redirect")
                results.append(
                    {
                        "component": kind,
                        "case": case,
                        "status": "PASS",
                        "initial_exit": result.returncode,
                        "seconds": round(elapsed, 3),
                        "docker_state": health_state(probe),
                        "redirect_target_requests": redirects,
                    }
                )
            finally:
                for name in {server, probe}:
                    subprocess.run(
                        ["docker", "rm", "-f", name], capture_output=True, timeout=20
                    )
    # A healthy maintenance endpoint must not hide a dead app listener.
    server, probe = ("w07-ci04-hold-" + uuid4().hex for _ in range(2))
    try:
        command(
            "run",
            "-d",
            "--name",
            probe,
            "--network",
            "none",
            *LIMITS,
            "-e",
            "PORT=8080",
            "--health-interval",
            "1s",
            "--health-start-period",
            "1ms",
            "--health-retries",
            "1",
            "--entrypoint",
            "sh",
            web,
            "-ec",
            caddy_command(
                "{\n admin off\n auto_https off\n}\nhttp://:8080 {\n respond /frontend-health ok 200\n}\n",
                wrapped=True,
            ),
        )
        time.sleep(0.4)
        require(
            command(
                "exec", probe, "wget", "-qO-", "http://127.0.0.1:8080/frontend-health"
            )
            == "ok",
            "Hold fixture is not alive",
        )
        wait_state(probe, "unhealthy")
        results.append(
            {
                "component": "frontend",
                "case": "hold-ok-app-dead",
                "status": "PASS",
                "docker_state": "unhealthy",
            }
        )
        command("stop", "-t", "1", probe)
        require(health_state(probe) == "stopped", "Stopped process counted as healthy")
        results.append(
            {
                "component": "frontend",
                "case": "stopped",
                "status": "PASS",
                "docker_state": "stopped",
            }
        )
    finally:
        for name in (probe, server):
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=20
            )
    # Default production command, no PORT override and real Caddy rather than
    # an HTTP fixture. Port 8080 must be the application listener.
    default = "w07-ci04-default-" + uuid4().hex
    try:
        command(
            "run",
            "-d",
            "--name",
            default,
            "--network",
            "none",
            *LIMITS,
            "--health-interval",
            "1s",
            "--health-start-period",
            "1s",
            "-e",
            "BACKEND_UPSTREAM=127.0.0.1:8000",
            web,
        )
        wait_state(default, "healthy")
        require(
            command("exec", default, "id", "-u") == "10001",
            "Default Caddy user changed",
        )
        results.append(
            {
                "component": "frontend",
                "case": "default-app",
                "status": "PASS",
                "docker_state": "healthy",
            }
        )
    finally:
        subprocess.run(["docker", "rm", "-f", default], capture_output=True, timeout=20)
    wrapped = "w07-ci04-wrapped-" + uuid4().hex
    try:
        command(
            "run",
            "-d",
            "--name",
            wrapped,
            "--network",
            "none",
            *LIMITS,
            "--health-interval",
            "1s",
            "--health-start-period",
            "1s",
            "-e",
            "PORT=8080",
            "-e",
            "HEALTH_NOISE=irrelevant\nPORT=9999",
            "--entrypoint",
            "sh",
            web,
            "-ec",
            caddy_command(
                "{\n admin off\n auto_https off\n}\nhttp://:8081 {\n respond /frontend-health ok 200\n}\n",
                wrapped=True,
            ),
        )
        wait_state(wrapped, "healthy")
        results.append(
            {
                "component": "frontend",
                "case": "wrapped-app",
                "status": "PASS",
                "docker_state": "healthy",
            }
        )
    finally:
        subprocess.run(["docker", "rm", "-f", wrapped], capture_output=True, timeout=20)
    for case, port in (
        ("invalid-port-env", "8081x"),
        ("empty-port-env", ""),
        ("multiline-port-env", "8081\nPORT=8080"),
        ("ambiguous-caddy", "8081"),
        ("non-caddy-listener", "8081"),
    ):
        print("Health parser fixture " + case, flush=True)
        name = "w07-ci04-parser-" + uuid4().hex
        config = "{\n admin off\n auto_https off\n}\nhttp://:8081 {\n respond /frontend-health ok 200\n}\n"
        start = caddy_command(config, port=port)
        if case == "ambiguous-caddy":
            second = base64.b64encode(
                config.replace(":8081", ":8082").encode()
            ).decode()
            start = caddy_command(config, wrapped=True).replace(
                " & wait",
                " & printf %s "
                + second
                + " | base64 -d > /tmp/second.caddy; caddy run --config /tmp/second.caddy --adapter caddyfile & wait",
            )
        elif case == "non-caddy-listener":
            # The minimal runtime intentionally has no BusyBox httpd applet.
            # A synthetic raw listener needs only the already-required nc.
            start = "while true; do printf 'HTTP/1.0 200 OK\\r\\nContent-Length: 2\\r\\n\\r\\nok' | nc -l -p 8081 >/dev/null; done"
        try:
            command(
                "run",
                "-d",
                "--name",
                name,
                "--network",
                "none",
                *LIMITS,
                "--health-interval",
                "1s",
                "--health-start-period",
                "1ms",
                "--health-retries",
                "1",
                "--entrypoint",
                "sh",
                web,
                "-ec",
                start,
            )
            time.sleep(0.4)
            require(
                command(
                    "exec",
                    name,
                    "wget",
                    "-qO-",
                    "http://127.0.0.1:8081/frontend-health",
                )
                == "ok",
                "Parser fixture listener is not alive",
            )
            wait_state(name, "unhealthy")
            results.append(
                {
                    "component": "frontend",
                    "case": case,
                    "status": "PASS",
                    "docker_state": "unhealthy",
                }
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=20
            )
    return results


def volume_matrix(api, rollback):
    results = []
    snapshots = {}
    for case in ("fresh", "uid10001", "root-legacy", "root-shared", "insufficient"):
        volume = "w07-ci04-media-" + uuid4().hex
        command(
            "volume", "create", "--label", "ai-flower.scope=ci04-disposable", volume
        )

        def execute(code, *, root=False, image=api, readonly=False, user=None):
            # UID 0 is confined to fixture metadata initialization/snapshot. It
            # never starts the application and never mounts an existing volume.
            extra = (
                (
                    "--user",
                    "0:0",
                    "--cap-add",
                    "CHOWN",
                    "--cap-add",
                    "DAC_OVERRIDE",
                    "--cap-add",
                    "FOWNER",
                )
                if root
                else ()
            )
            if user is not None:
                extra = ("--user", user)
            mount = f"type=volume,source={volume},target={MOUNT}" + (
                ",readonly" if readonly else ""
            )
            return subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    *LIMITS,
                    "--read-only",
                    *extra,
                    "--mount",
                    mount,
                    "--entrypoint",
                    "python",
                    image,
                    "-B",
                    "-c",
                    code,
                ],
                capture_output=True,
                timeout=30,
            )

        def snapshot():
            result = execute(
                f"""
import hashlib,json
from pathlib import Path
root=Path('{MOUNT}')
files={{str(p.relative_to(root)):{{'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
'uid':p.stat().st_uid,'gid':p.stat().st_gid,'mode':oct(p.stat().st_mode&0o777)}}
for p in root.rglob('*') if p.is_file()}}
directories={{str(p.relative_to(root)):{{'uid':p.stat().st_uid,'gid':p.stat().st_gid,'mode':oct(p.stat().st_mode&0o777)}} for p in root.rglob('*') if p.is_dir()}}
print(json.dumps({{'files':files,'directories':directories}}))
""",
                root=True,
                readonly=True,
            )
            require(result.returncode == 0, "Fixture snapshot failed")
            return json.loads(result.stdout)

        operation = f"""
from pathlib import Path
from app.services.product_media import save_product_image
import os,json
root=Path('{MEDIA}')
require_uid=os.getuid()==10001 and os.getgid()==10001
if not require_uid: raise RuntimeError('image UID/GID changed')
root.mkdir(parents=True,exist_ok=True)
ref=save_product_image(root,1,'.png',b'ci04-synthetic-product')
p=root/Path(ref).name
if p.read_bytes()!=b'ci04-synthetic-product': raise RuntimeError('product bytes changed')
private=root/'delivery_photos'
private.mkdir(exist_ok=True)
from tempfile import NamedTemporaryFile
with NamedTemporaryFile(dir=private,delete=False) as file:
    file.write(b'ci04-private'); path=Path(file.name)
if path.stat().st_mode&0o777!=0o600: raise RuntimeError('private permissions widened')
if path.read_bytes()!=b'ci04-private': raise RuntimeError('private bytes changed')
path.unlink(); p.unlink()
print('PASS')
"""
        try:
            if case != "fresh":
                owner = (
                    10001
                    if case == "uid10001"
                    else (20002 if case == "insufficient" else 0)
                )
                mode = "0o755" if case == "root-shared" else "0o750"
                prepared = execute(
                    f"""
import os
from pathlib import Path
root=Path('{MEDIA}'); root.mkdir(parents=True,exist_ok=True)
for directory in (root,root/'nested',root/'delivery_photos'):
    directory.mkdir(exist_ok=True); os.chown(directory,{owner},{owner}); directory.chmod({mode})
for name,mode in [('public.dat',0o644),('nested/private.dat',0o600),('delivery_photos/proof.dat',0o600)]:
    path=root/name; path.write_bytes(('ci04-'+name).encode()); os.chown(path,{owner},{owner}); path.chmod(mode)
""",
                    root=True,
                )
                require(
                    prepared.returncode == 0, "Fixture ownership initialization failed"
                )
            before = snapshot()
            require(
                len(before["files"]) == (0 if case == "fresh" else 3),
                "Fixture inventory unexpectedly incomplete",
            )
            reads = execute(
                f"""
import json
from pathlib import Path
root=Path('{MEDIA}'); result={{}}
for name in ('public.dat','nested/private.dat','delivery_photos/proof.dat'):
    try: (root/name).read_bytes(); result[name]=True
    except OSError: result[name]=False
print(json.dumps(result))
"""
            )
            require(reads.returncode == 0, "Read compatibility probe failed")
            readable = json.loads(reads.stdout)
            expected_reads = {
                name: case == "uid10001"
                or (case == "root-shared" and name == "public.dat")
                for name in (
                    "public.dat",
                    "nested/private.dat",
                    "delivery_photos/proof.dat",
                )
            }
            require(
                readable == expected_reads,
                "Legacy file read matrix differs from ownership/mode",
            )
            result = execute(operation)
            compatible = case in {"fresh", "uid10001"}
            require(
                (result.returncode == 0) == compatible,
                "Unexpected volume compatibility " + case,
            )
            after = snapshot()
            require(
                after["files"] == before["files"]
                and all(
                    after["directories"].get(key) == value
                    for key, value in before["directories"].items()
                ),
                "Legacy media bytes or metadata changed",
            )
            new_directories = sorted(
                set(after["directories"]) - set(before["directories"])
            )
            require(
                not new_directories
                or case == "fresh"
                and new_directories
                == ["delivery_photos/commercial-live/delivery_photos"],
                "Unexpected directory creation",
            )
            if compatible:
                require(
                    execute(operation).returncode == 0,
                    "Restart changed volume compatibility",
                )
                denied = execute(operation, readonly=True)
                require(
                    denied.returncode != 0, "Read-only volume unexpectedly writable"
                )
                denied = execute(
                    f"from pathlib import Path; list(Path('{MEDIA}').iterdir())",
                    user="20002:20002",
                    readonly=True,
                )
                require(
                    denied.returncode != 0,
                    "Unrelated OS user can traverse private commercial media",
                )
            old_readable = None
            if rollback and before["files"]:
                # Enumerate trusted snapshot paths explicitly: rglob can silently
                # skip inaccessible directories and create a false rollback PASS.
                expected_paths = list(before["files"])
                read_old = execute(
                    f"""
from pathlib import Path
root=Path('{MOUNT}')
for name in {expected_paths!r}: (root/name).read_bytes()
""",
                    image=rollback,
                    readonly=True,
                )
                old_readable = read_old.returncode == 0
            results.append(
                {
                    "case": case,
                    "test": "PASS",
                    "runtime_compatible": compatible,
                    "deployment_gate": (
                        "PASS" if compatible else "OWNER_OWNERSHIP_PLAN_REQUIRED"
                    ),
                    "read_compatibility": readable,
                    "old_image_cap_drop_all_readable": old_readable,
                    "sha256_unchanged": True,
                    "metadata_unchanged": True,
                    "preserved_file_count": len(before["files"]),
                    "new_directories": new_directories,
                }
            )
            snapshots[case] = {"before": before, "after": after}
        finally:
            spec = json.loads(command("volume", "inspect", volume))[0]
            require(
                spec.get("Labels", {}).get("ai-flower.scope") == "ci04-disposable",
                "Refusing cleanup of non-fixture volume",
            )
            command("volume", "rm", volume)
    return results, snapshots


def run(destination):
    destination = Path(destination)
    subjects = observe_pair(os.environ["GITHUB_SHA"])
    rollback = os.environ["CI04_ROLLBACK_IMAGE"]
    rollback_metadata = json.loads(command("inspect", rollback))[0]
    from w07_evidence import export_identity

    rollback_subject = export_identity(
        rollback,
        rollback_metadata["Config"]["Labels"]["org.opencontainers.image.revision"],
    )
    require(
        rollback_subject["revision"] == ROLLBACK_REVISION
        and rollback_subject["config_digest"] == ROLLBACK_CONFIG,
        "Unapproved rollback image",
    )
    require(
        all(s["user"] == "10001:10001" and s["healthcheck"] for s in subjects.values()),
        "Non-root/HEALTHCHECK missing from selected pair",
    )
    configs = {}
    for component, subject in subjects.items():
        config = json.loads(command("inspect", subject["daemon_id"]))[0]["Config"][
            "Healthcheck"
        ]
        require(
            all(
                config.get(key) == value
                for key, value in {
                    "Interval": 30_000_000_000,
                    "Timeout": 3_000_000_000,
                    "StartPeriod": 30_000_000_000,
                    "Retries": 3,
                }.items()
            ),
            "Unexpected image health timing",
        )
        configs[component] = config
    health = health_matrix(
        subjects["backend"]["daemon_id"], subjects["frontend"]["daemon_id"]
    )
    media, snapshots = volume_matrix(subjects["backend"]["daemon_id"], rollback)
    proof = {
        "context": run_context(),
        "subjects": subjects,
        "health": health,
        "volume": media,
        "synthetic_media": snapshots,
        "scope": "LOCAL/TEST ONLY",
        "health_config": configs,
        "rollback_subject": rollback_subject,
        "rollback_scope": "READ_ONLY_MEDIA_CAP_DROP_ALL",
        "rollback_reference": ROLLBACK_REFERENCE,
    }
    (destination / "ci04-health-volume.json").write_text(
        json.dumps(proof, indent=2) + "\n"
    )
    from w07_timezone_contract import record

    record(destination, subjects["backend"], rollback_subject, run_context())
    print("PASS local health failure matrix and non-root synthetic volume matrix")


if __name__ == "__main__":
    run(sys.argv[1])
