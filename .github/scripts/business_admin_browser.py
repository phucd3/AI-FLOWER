"""Run the existing Admin journey against the exact pair in a disposable COD fixture."""

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def load_fixture():
    path = ROOT / "backend/tests/integration/run_commercial_release.py"
    spec = importlib.util.spec_from_file_location("business_admin_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    # Direct script execution supplies this directory automatically. File-based
    # loading needs the same trusted sibling imports, only during module load.
    with patch.object(sys, "path", [str(path.parent), *sys.path]):
        spec.loader.exec_module(fixture)
    return fixture


def adapt_browser(source, output):
    replacements = {
        "const origin = 'https://defense.flower.test'": "const origin = 'https://pilot.flower.test'",
        "const { password, spki, baseline } = JSON.parse(readFileSync(0, 'utf8'))":
            "const { password } = JSON.parse(readFileSync(0, 'utf8'))\nconst baseline = false",
        "executablePath: '/ms-playwright/chromium-1208/chrome-linux64/chrome'":
            "executablePath: process.env.BROWSER_EXECUTABLE",
        "args: ['--no-proxy-server', '--host-resolver-rules=MAP defense.flower.test 127.0.0.1',\n"
        "    '--ignore-certificate-errors-spki-list=' + spki]":
            "args: ['--no-proxy-server', '--host-resolver-rules=MAP pilot.flower.test 127.0.0.1:' + process.argv[2]]",
        "{ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' }":
            "{ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block', ignoreHTTPSErrors: true }",
        "  if (request.method() === 'GET' && !baseline) {\n"
        "    if (request.resourceType() === 'document') return route.fulfill({ path: '/build/index.html' })\n"
        "    if (/^\\/assets\\/[\\w.-]+$/.test(url.pathname)) return route.fulfill({ path: '/build' + url.pathname })\n"
        "  }\n": "",
    }
    for old, new in replacements.items():
        if source.count(old) != 1:
            raise ValueError("Admin browser adapter does not match the tracked harness")
        source = source.replace(old, new)
    return source.replace("/evidence/", output.as_posix() + "/")


def main():
    revision = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Full CI revision required")
    for variable in ("COMMERCIAL_TEST_API_IMAGE", "COMMERCIAL_TEST_WEB_IMAGE"):
        image = os.environ[variable]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
            raise ValueError("An immutable candidate image ID is required")
        observed = subprocess.check_output([
            "docker", "image", "inspect", "--format",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}', image,
        ], text=True, timeout=20).strip()
        if observed != revision:
            raise ValueError("Admin browser image revision mismatch")
    evidence = Path(os.environ["BUSINESS_ADMIN_EVIDENCE"]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    original = ROOT / "frontend/e2e/admin-read-budget.mjs"
    adapted = adapt_browser(original.read_text(encoding="utf-8"), evidence)
    fixture = load_fixture()
    run = subprocess.run
    intercepted = False
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".mjs", prefix=".business-admin-",
                                     dir=original.parent, delete=False) as stream:
        stream.write(adapted)
        generated = Path(stream.name)
    try:
        def run_browser(args, *positional, **kwargs):
            nonlocal intercepted
            if len(args) > 1 and Path(str(args[1])).name == "cod-commercial-launch.mjs":
                if intercepted:
                    raise ValueError("Unexpected second COD browser invocation")
                intercepted = True
                result = run(args, *positional, **kwargs)
                result.check_returncode()
                # The first journey exercises Admin writes. Let its ordinary
                # rate window expire before measuring the independent read journey.
                time.sleep(31)
                time.sleep(31)
                passwords = json.loads(kwargs["input"])
                extra = dict(kwargs)
                extra.update(input=json.dumps({"password": passwords["ADMIN"]}), timeout=240)
                read_result = run(["node", str(generated), str(args[2])], *positional, **extra)
                read_result.check_returncode()
                report = json.loads((evidence / "browser.json").read_text(encoding="utf-8"))
                if len(report["checks"]) != 14 or not all(check["passed"] for check in report["checks"]):
                    raise ValueError("All fourteen Admin browser checks are required")
                return result
            return run(args, *positional, **kwargs)

        with patch.object(subprocess, "run", run_browser):
            fixture.main(reuse_staging=True, cod_only=True)
        if not intercepted:
            raise ValueError("COD fixture did not execute its browser")
    finally:
        generated.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
