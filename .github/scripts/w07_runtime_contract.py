"""Exercise exact immutable image IDs in a disposable loopback namespace."""

import base64
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4
from w07_evidence import observe_pair, run_context, require


def command(*args, **kwargs):
    result = subprocess.run(
        ["docker", *map(str, args)], capture_output=True, timeout=50, **kwargs
    )
    if result.returncode:
        raise RuntimeError("W07 runtime contract Docker operation failed")
    return result.stdout.decode().strip()


def healthy_container(name):
    for _ in range(20):
        spec = json.loads(command("inspect", name))[0]
        require(spec["State"]["Running"], "Health cannot pass for a stopped process")
        if spec["State"].get("Health", {}).get("Status") == "healthy":
            return
        time.sleep(0.5)
    raise ValueError("Docker HEALTHCHECK did not become healthy")


def run(backend, frontend, evidence):
    context = run_context()
    subjects = observe_pair(context["revision"])
    require(
        backend == subjects["backend"]["daemon_id"]
        and frontend == subjects["frontend"]["daemon_id"],
        "Runtime arguments differ from independently observed pair",
    )
    for image in (backend, frontend):
        if not image.startswith("sha256:") or len(image) != 71:
            raise ValueError("Bind immutable local image IDs before testing")
    root = Path(__file__).resolve().parent / "w07_contract"
    fixture, web = ["w07-contract-" + uuid4().hex for _ in range(2)]
    flags = (
        "--pull",
        "never",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--cpus",
        "1",
        "--memory",
        "256m",
        "--pids-limit",
        "60",
    )
    try:
        command(
            "run",
            "-d",
            "--name",
            fixture,
            "--network",
            "none",
            *flags,
            "--read-only",
            "--user",
            "65534:65534",
            "--mount",
            f"type=bind,source={root},target=/fixture,readonly",
            "--entrypoint",
            "python",
            backend,
            "-B",
            "/fixture/upstream.py",
        )
        hold = (root / "hold.caddy").read_text()
        # Append the archived hold listener to the exact image configuration.
        encoded = base64.b64encode(hold.encode()).decode()
        start = (
            "umask 077; cat /etc/caddy/Caddyfile > /tmp/Caddyfile.cutover; "
            f"printf %s {encoded} | base64 -d >> /tmp/Caddyfile.cutover; "
            "export PORT=8081; exec caddy run --config /tmp/Caddyfile.cutover --adapter caddyfile"
        )
        command(
            "run",
            "-d",
            "--name",
            web,
            "--network",
            "container:" + fixture,
            "--health-interval",
            "1s",
            "--health-start-period",
            "1s",
            *flags,
            "-e",
            "BACKEND_UPSTREAM=127.0.0.1:8000",
            "-e",
            "COMMERCIAL_PROXY_SECRET=proxy-contract-test",
            "--entrypoint",
            "/bin/sh",
            frontend,
            "-ec",
            start,
        )
        for cycle in ("start", "restart"):
            if cycle == "restart":
                command("restart", "-t", "5", web)
            healthy_container(web)
            command(
                "run",
                "--rm",
                "--network",
                "container:" + fixture,
                *flags,
                "--read-only",
                "--mount",
                f"type=bind,source={root},target=/fixture,readonly",
                "--entrypoint",
                "python",
                backend,
                "-B",
                "/fixture/probe.py",
                "8081",
                "commercial",
            )
            command(
                "exec",
                web,
                "sh",
                "-ec",
                'test "$(id -u)" = 10001; test "$(stat -c %a /tmp/Caddyfile.cutover)" = 600; '
                "test -w /config/caddy; test -w /data/caddy; test -w /cache/caddy; "
                "test -s /config/caddy/autosave.json; test -s /etc/ssl/certs/ca-certificates.crt; "
                'test -z "$(command -v go)"; test -z "$(command -v gcc)"',
            )
            spec = json.loads(command("inspect", web))[0]
            require(
                not spec["HostConfig"]["PortBindings"],
                "Published port bypasses isolation",
            )
            require(
                "ALL" in spec["HostConfig"]["CapDrop"]
                and "no-new-privileges" in spec["HostConfig"]["SecurityOpt"],
                "Runtime security options missing",
            )
        command("stop", "--timeout", "8", web)
        if command("inspect", "--format", "{{.State.ExitCode}}", web) != "0":
            raise ValueError("Graceful shutdown failed")
        proof = dict(
            status="PASS",
            backend=backend,
            frontend=frontend,
            uid=10001,
            listeners=[8080, 8081],
            restart=True,
            graceful_shutdown=True,
            routing=["SPA", "API", "media", "WebSocket", "callback"],
            upstream="mock",
            network="isolated-loopback",
            context=context,
            subjects=subjects,
            maintenance_headers=True,
            health_readiness=True,
            filesystem_permissions=True,
            cap_drop_all=True,
            no_new_privileges=True,
            no_published_ports=True,
        )
        Path(evidence, "runtime-contract.json").write_text(
            json.dumps(proof, indent=2) + "\n"
        )
    finally:
        for name in (web, fixture):
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=15
            )


if __name__ == "__main__":
    import sys

    run(
        os.environ["COMMERCIAL_TEST_API_IMAGE"],
        os.environ["COMMERCIAL_TEST_WEB_IMAGE"],
        sys.argv[1],
    )
