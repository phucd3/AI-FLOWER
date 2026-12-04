"""Verify each pushed registry manifest against the exact locally scanned image."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import urllib.error
from urllib.parse import urlencode
from urllib.request import Request, urlopen


REGISTRY = "ghcr.io"
MANIFEST_TYPES = ", ".join((
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))


def get(url, headers):
    with urlopen(Request(url, headers=headers), timeout=35) as response:
        return response.read(), response.headers


def fetch_manifest(repository, digest, login=None):
    basic = {} if login is None else {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
    token_query = urlencode({"service": REGISTRY, "scope": f"repository:{repository}:pull"})
    token_data, _ = get(f"https://{REGISTRY}/token?{token_query}", basic)
    token = json.loads(token_data)["token"]
    return get(f"https://{REGISTRY}/v2/{repository}/manifests/{digest}",
               {"Authorization": "Bearer " + token, "Accept": MANIFEST_TYPES})


def inspect(image):
    return json.loads(subprocess.check_output(["docker", "image", "inspect", "--format", "{{json .}}", image]))


def loaded_config_digest(image):
    with tempfile.TemporaryDirectory() as directory:
        saved = Path(directory) / "image.tar"
        subprocess.run(["docker", "image", "save", "--output", str(saved), image], check=True)
        with tarfile.open(saved, "r:*") as archive:
            (manifest,) = json.load(archive.extractfile("manifest.json"))
            config = archive.extractfile(manifest["Config"]).read()
    return "sha256:" + hashlib.sha256(config).hexdigest()


def run():
    evidence = Path(os.environ["RUNNER_TEMP"]) / "demo-public-images"
    sha = os.environ["GITHUB_SHA"]
    owner = os.environ["GITHUB_REPOSITORY_OWNER"].lower()
    actor = os.environ["GITHUB_ACTOR"]
    credential = os.environ["GHCR_TOKEN"]
    image_results = {}
    # Keep registry authentication in the job's temporary Docker context only.
    subprocess.run(["docker", "login", REGISTRY, "--username", actor, "--password-stdin"],
                   input=credential.encode(), check=True, stdout=subprocess.DEVNULL)
    try:
        for component in ("backend", "frontend"):
            scanned = json.loads((evidence / f"{component}-content.json").read_text())
            image_id = os.environ[f"DEMO_RELEASE_{component.upper()}_ID"]
            local = inspect(image_id)
            if local["Id"] != image_id or scanned["diff_ids"] != local["RootFS"]["Layers"]:
                raise SystemExit("Scanned image no longer matches the local image")
            repository = f"{owner}/ai-flower-demo-{component}"
            tag = f"{REGISTRY}/{repository}:sha-{sha}"
            subprocess.run(["docker", "tag", image_id, tag], check=True)
            pushed = subprocess.check_output(["docker", "push", tag]).decode()
            match = re.findall(r"digest: (sha256:[0-9a-f]{64})\b", pushed)
            if len(match) != 1:
                raise SystemExit("Registry did not return one manifest digest")
            digest = match[0]
            raw, headers = fetch_manifest(repository, digest, login=f"{actor}:{credential}")
            manifest = json.loads(raw)
            if (headers.get("Docker-Content-Digest") != digest
                    or "sha256:" + hashlib.sha256(raw).hexdigest() != digest
                    or manifest["config"]["digest"] != scanned["config_digest"]
                    or len(manifest["layers"]) != scanned["layers"]):
                raise SystemExit("Registry manifest/config does not match the scanned artifact")
            reference = f"{REGISTRY}/{repository}@{digest}"
            subprocess.run(["docker", "pull", "--platform", "linux/amd64", reference], check=True)
            pulled = inspect(reference)
            if (pulled["Os"], pulled["Architecture"], loaded_config_digest(reference), pulled["RootFS"]["Layers"]) != (
                    "linux", "amd64", scanned["config_digest"], scanned["diff_ids"]):
                raise SystemExit("Pulled image differs from the security-scanned image")
            anonymous = False
            try:
                public_manifest, public_headers = fetch_manifest(repository, digest)
            except urllib.error.HTTPError as error:
                if error.code not in (401, 403, 404):
                    raise
            else:
                anonymous = public_manifest == raw and public_headers.get("Docker-Content-Digest") == digest
                if not anonymous:
                    raise SystemExit("Unexpected anonymous manifest")
            image_results[component] = {"reference": reference, "platform": scanned["platform"],
                                        "manifest_digest": digest, "config_digest": scanned["config_digest"],
                                        "layers": [item["digest"] for item in manifest["layers"]],
                                        "diff_ids": scanned["diff_ids"], "anonymous_manifest": anonymous}
            print(f"{component}: {reference} anonymous manifest={anonymous}", flush=True)
    finally:
        subprocess.run(["docker", "logout", REGISTRY], check=False, stdout=subprocess.DEVNULL)
    (evidence / "registry-verification.json").write_text(
        json.dumps({"commit": sha, "policy": "PASS", "images": image_results}, indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
