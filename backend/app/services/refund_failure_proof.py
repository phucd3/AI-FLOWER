"""Single immutable envelope for an independently verified domestic bank failure proof.

The caller serializes publish and reconcile with the parent Order lock. The
event binds the envelope digest. File publication precedes the DB commit;
reconcile may remove a crash remnant only after reading committed state.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from fastapi import HTTPException


DIGEST = re.compile(r"[a-f0-9]{64}")
CASE_ID = re.compile(r"[a-f0-9]{32}")
PHOTO_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
MISSING = "Không tìm thấy chứng từ xác minh chưa chi"
MISMATCH = "Chứng từ lưu trữ không khớp hồ sơ"
IO_FAILURE = "Chưa lưu hoặc đối soát được chứng từ xác minh chưa chi."


@dataclass(frozen=True)
class Proof:
    metadata: dict
    image: bytes

    def encoded(self) -> bytes:
        return json.dumps(self.metadata, sort_keys=True, ensure_ascii=True).encode("ascii") + b"\n" + self.image

    def reference(self) -> str:
        return "failed-proof:" + sha256(self.encoded()).hexdigest()


def _prefix(case_id):
    if not CASE_ID.fullmatch(case_id):
        raise HTTPException(404, MISSING)
    return f"finance_refund_proof_{case_id}_"


def sync_directory(root: Path):
    # The supported Commercial image runs on Linux. Windows local fixtures use
    # the file fsync and atomic same-directory publication.
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish(root: Path, case_id: str, proof: Proof):
    content = proof.encoded()
    digest = proof.reference().removeprefix("failed-proof:")
    prefix = _prefix(case_id)
    target = root / f"{prefix}{digest}.proof"
    temp = None
    try:
        if target.exists():
            if target.read_bytes() != content:
                raise HTTPException(409, MISMATCH)
            sync_directory(root)
            return
        with tempfile.NamedTemporaryFile(dir=root, prefix=prefix, suffix=".stage", delete=False) as f:
            temp = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, target)
        temp.unlink()
        temp = None
        sync_directory(root)
    except OSError:
        raise HTTPException(503, IO_FAILURE) from None
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def reconcile(root: Path, case_id: str, referenced: str | None):
    """Remove only this case's new-format remnants under the same DB Order lock."""
    prefix = _prefix(case_id)
    kept_digest = referenced.removeprefix("failed-proof:") if referenced else None
    changed = False
    try:
        for path in root.glob(f"{prefix}*"):
            tail = path.name.removeprefix(prefix)
            if tail.endswith(".proof"):
                digest = tail.removesuffix(".proof")
                if not DIGEST.fullmatch(digest) or digest == kept_digest:
                    continue
            elif not re.fullmatch(r"[A-Za-z0-9_]{8}\.stage", tail):
                continue
            path.unlink(missing_ok=True)
            changed = True
        if changed:
            sync_directory(root)
    except OSError:
        raise HTTPException(503, IO_FAILURE) from None


def read(root: Path, case_id: str, reference: str, *, parcel_id: int, actor: int) -> Proof:
    _prefix(case_id)
    digest = reference.removeprefix("failed-proof:")
    if not reference.startswith("failed-proof:") or not DIGEST.fullmatch(digest):
        raise HTTPException(404, MISSING)
    try:
        envelope = root / f"{_prefix(case_id)}{digest}.proof"
        if envelope.exists():
            raw = envelope.read_bytes()
            if sha256(raw).hexdigest() != digest:
                raise HTTPException(409, MISMATCH)
            meta_bytes, _, image = raw.partition(b"\n")
            meta = json.loads(meta_bytes)
        else:
            # Existing checkpoints used an image digest and a JSON sidecar.
            legacy = root / f"finance_failed_{case_id}_{digest}.json"
            meta = json.loads(legacy.read_bytes())
            extension = meta.get("proof_extension")
            if extension not in PHOTO_TYPES or meta.get("proof_sha256") != digest:
                raise HTTPException(409, MISMATCH)
            image = (root / f"finance_failed_{case_id}_{digest}{extension}").read_bytes()
        if (not isinstance(meta, dict) or meta.get("case_id") != case_id or meta.get("parcel_id") != parcel_id
                or meta.get("verified_by") != actor or meta.get("outcome") != "NOT_EXECUTED"
                or PHOTO_TYPES.get(meta.get("proof_extension")) != meta.get("proof_type")
                or not meta.get("proof_type") or not meta.get("movement_ref")
                or not meta.get("verified_amount_vnd") or sha256(image).hexdigest() != meta.get("proof_sha256")):
            raise HTTPException(409, MISMATCH)
        return Proof(meta, image)
    except FileNotFoundError:
        raise HTTPException(404, MISSING) from None
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(409, MISMATCH) from None
    except OSError:
        raise HTTPException(503, IO_FAILURE) from None
