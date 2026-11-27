"""Run the offline backend suite from a fresh directory, with disposable state."""

import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def main() -> int:
    backend = Path(__file__).resolve().parent
    # Naming the individual files preserves the PostgreSQL suite's target guard.
    tests = backend / "tests"
    files = sorted(path for path in tests.rglob("test_*.py")
                   if tests / "integration" not in path.parents)
    if not files:
        raise RuntimeError("No offline tests found")
    with tempfile.TemporaryDirectory(prefix="flower-regression-") as directory:
        root = Path(directory).resolve()
        env = {
            name: os.environ[name]
            for name in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                         "USERPROFILE", "APPDATA", "LOCALAPPDATA")
            if name in os.environ
        }
        env.update({
            "APP_ENV": "test",
            "DATABASE_URL": f"sqlite:///{(root / 'regression.db').as_posix()}",
            "MEDIA_ROOT": str(root / "media"),
            "JWT_SECRET": secrets.token_hex(32),
            "DELIVERY_OTP_SECRET": secrets.token_hex(32),
            "DELIVERY_OTP_LEGACY_SECRET": secrets.token_hex(32),
            "PYTHONPATH": str(backend),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "TEMP": str(root),
            "TMP": str(root),
            "TMPDIR": str(root),
        })
        args = [sys.executable, "-m", "pytest", "-q", "--tb=line", "-p",
                "no:cacheprovider", "-o", "faulthandler_timeout=30",
                "--basetemp", str(root / "pytest"), *map(str, files)]
        try:
            return subprocess.run(args, cwd=root, env=env, timeout=300).returncode
        except subprocess.TimeoutExpired:
            print("Offline regression timed out after 300 seconds.", file=sys.stderr)
            return 124


if __name__ == "__main__":
    raise SystemExit(main())
