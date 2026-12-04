"""Inspect saved release images without printing any matching material."""

import argparse
import hashlib
import json
from pathlib import PurePosixPath
import re
import tarfile


SENSITIVE_NAME = re.compile(
    r"(^|/)(\.git|\.gnupg|\.ssh|backup|backups|delivery_photos)(/|$)"
    r"|(^|/)\.env(\.|$)|\.(dump|sqlite3?|dpapi|pfx|p12)$",
    re.IGNORECASE,
)
FORBIDDEN = re.compile(
    rb"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----\r?\n[A-Za-z0-9+/]{40,}"
    rb"|(?:gh[pousr]_[A-Za-z0-9]{32,}|github_pat_[A-Za-z0-9_]{70,})"
    rb"|maps\.vietmap\.vn/[^\s\"'<>]+[?&](?:apikey|api_key)="
    rb"|(?:Disposable browser fixture|Fixture address|qa@example\.org)",
    re.IGNORECASE,
)
DATABASE_DSN = re.compile(rb"postgres(?:ql)?(?:\+\w+)?://[^\s:/]+:[^\s/@]{8,}@", re.IGNORECASE)
APPROVED_FRONTEND = (
    "public-registration-2026-12-v2", "owner-pilot-2026-12-v2", "floweraimarket@gmail.com",
    "Trương Thành Phúc – AI FLOWER", "48 Ngọc Trục",
)


def scan_blob(blob, *, application=False):
    if FORBIDDEN.search(blob) or (application and DATABASE_DSN.search(blob)):
        raise SystemExit("Publication blocked: prohibited material in image content or metadata")


def audit(archive_path, component, revision):
    files = layers = 0
    required = {value.encode(): False for value in APPROVED_FRONTEND}
    with tarfile.open(archive_path, "r:*") as archive:
        (manifest,) = json.load(archive.extractfile("manifest.json"))
        raw = archive.extractfile(manifest["Config"]).read()
        scan_blob(raw, application=True)
        config = json.loads(raw)
        if (config["os"], config["architecture"], config["config"]["Labels"].get(
                "org.opencontainers.image.revision")) != ("linux", "amd64", revision):
            raise SystemExit("Publication blocked: unexpected image architecture or revision")
        for entry in config["config"].get("Env", []):
            key = entry.partition("=")[0]
            if re.search(r"SECRET|TOKEN|PASSWORD|DATABASE_URL|PRIVATE_KEY|API_KEY", key):
                raise SystemExit("Publication blocked: sensitive runtime variable baked into image")
        for name in manifest["Layers"]:
            with tarfile.open(fileobj=archive.extractfile(name), mode="r|*") as layer:
                for member in layer:
                    if not member.isfile():
                        continue
                    path = PurePosixPath(member.name)
                    if SENSITIVE_NAME.search(path.as_posix()):
                        raise SystemExit("Publication blocked: secret, backup or operational-data path in layer")
                    if component == "frontend" and path.as_posix().lstrip("./").startswith((
                            "srv/academic/", "srv/mis-demo.html", "srv/ecommerce-demo.html")):
                        raise SystemExit("Publication blocked: Academic content in Commercial image")
                    source = layer.extractfile(member)
                    application = path.as_posix().lstrip("./").startswith(("app/", "srv/"))
                    tail = b""
                    for chunk in iter(lambda: source.read(1 << 20), b""):
                        data = tail + chunk
                        scan_blob(data, application=application)
                        if component == "frontend" and path.suffix == ".js":
                            for value in required:
                                required[value] |= value in data
                        tail = data[-1024:]
                    files += 1
                layers += 1
    if component == "frontend" and not all(required.values()):
        raise SystemExit("Publication blocked: approved v2 terms/operator absent from the bundle")
    if layers == 0 or files == 0 or layers != len(config["rootfs"]["diff_ids"]):
        raise SystemExit("Publication blocked: layer inventory is incomplete")
    return {"status": "PASS", "revision": revision, "platform": "linux/amd64",
            "config_digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "diff_ids": config["rootfs"]["diff_ids"], "layers": layers, "regular_files": files}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive")
    parser.add_argument("component", choices=("backend", "frontend"))
    parser.add_argument("revision")
    args = parser.parse_args()
    print(json.dumps(audit(args.archive, args.component, args.revision), indent=2))
