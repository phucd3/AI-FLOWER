"""Canonical references for managed product images without deleting originals."""

import hashlib
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, urlsplit

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MANAGED_NAME = re.compile(r"(?:[0-9a-f]{32}|product-[1-9][0-9]*-[0-9a-f]{64})\.(?:jpg|png|webp)")


def save_product_image(root: Path, uploader_id: int, extension: str, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    name = f"product-{uploader_id}-{digest}{extension}"
    # Atomic publication gives simultaneous uploads the same complete file.
    with NamedTemporaryFile(dir=root, prefix=".image-", delete=False) as scratch:
        temporary = Path(scratch.name)
        try:
            scratch.write(content)
            scratch.close()
            os.chmod(temporary, 0o644)
            try:
                os.link(temporary, root / name)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    return f"/media/{name}"


def image_name(url, origins):
    try:
        value = urlsplit(url)
        if value.netloc and f"{value.scheme}://{value.netloc}" not in origins:
            return None
        if value.scheme and not value.netloc:
            return None
        if any(key not in {"_cache", "cacheBust"} for key, _ in parse_qsl(value.query)):
            return None
        name = value.path.removeprefix("/media/")
        return name if value.path.startswith("/media/") and MANAGED_NAME.fullmatch(name) else None
    except ValueError:
        return None


def canonical_product_images(root, origins, cover, gallery, variants):
    hashes = {}
    canonical = {}

    def identities(urls):
        refs = []
        for url in urls or []:
            if not url:
                continue
            name = image_name(url, origins)
            if name and name not in hashes:
                path = root / name
                hashes[name] = None
                try:
                    if not path.is_symlink() and path.is_file():
                        with path.open("rb") as stream:
                            data = stream.read(MAX_IMAGE_BYTES + 1)
                        if 0 < len(data) <= MAX_IMAGE_BYTES:
                            hashes[name] = hashlib.sha256(data).hexdigest()
                except OSError:
                    pass
            digest = hashes.get(name)
            identity = f"sha256:{digest}" if digest else f"url:{url}"
            ref = canonical.setdefault(identity, url)
            if ref not in refs:
                refs.append(ref)
        return refs

    main = identities([cover, *(gallery or [])])
    preferred = main[0] if main else None
    return preferred, identities(gallery), [[ref for ref in identities(group) if ref != preferred] for group in variants]
