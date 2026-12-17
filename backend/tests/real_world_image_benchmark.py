"""Offline intake for consented product search benchmark photos."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
import re
import sys

from PIL import Image, ImageOps, UnidentifiedImageError


FIELDS = (
    "image_id", "image_path", "image_kind", "parent_image_id", "source_id",
    "source_group", "source_reference", "rights_reference", "pattern_group",
    "expected_product_ids", "flower_type", "color", "material", "capture_conditions",
    "expected_domain", "expected_result", "split",
)
KINDS = {"catalog", "derived", "independent"}
SPLITS = {"calibration", "holdout"}
RESULTS = {
    "IN_DOMAIN": {"MATCH", "NO_MATCH", "LOW_QUALITY_IMAGE"},
    "OUT_OF_DOMAIN": {"OUT_OF_DOMAIN", "LOW_QUALITY_IMAGE"},
    "AMBIGUOUS": {"AMBIGUOUS", "LOW_QUALITY_IMAGE"},
}
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 20_000_000
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
PRODUCT_ID = re.compile(r"[1-9][0-9]{0,9}")
NEAR_DUPLICATE_DISTANCE = 5


class IntakeError(ValueError):
    """An intake contract is violated."""


def required_identifier(value, label):
    if not IDENTIFIER.fullmatch(value):
        raise IntakeError(f"{label}: dùng ID thường 1–80 ký tự, chỉ chữ Latin, số, dấu . _ -")
    return value


def exclusive_write(path, content):
    with path.open("xb") as output:
        output.write(content)


def initialize(root):
    root.mkdir(parents=True, exist_ok=False)
    (root / "images").mkdir()
    (root / ".gitignore").write_text("*\n", encoding="ascii")
    with (root / "manifest.csv").open("x", encoding="utf-8-sig", newline="") as output:
        csv.writer(output).writerow(FIELDS)


def read_labels(root):
    try:
        contents = (root / "manifest.csv").read_bytes()
        records = csv.DictReader(io.StringIO(contents.decode("utf-8-sig")), strict=True)
        if tuple(records.fieldnames or ()) != FIELDS:
            raise IntakeError("manifest.csv: tiêu đề hoặc thứ tự cột khác manifest mẫu")
        rows = []
        for record in records:
            if None in record or any(value is None for value in record.values()):
                raise IntakeError(f"manifest.csv dòng {records.line_num}: sai số cột")
            rows.append({name: value.strip() for name, value in record.items()})
        return rows, sha256(contents).hexdigest()
    except (csv.Error, UnicodeError) as error:
        raise IntakeError("manifest.csv: cần CSV hợp lệ mã hóa UTF-8") from error


def image_path(root, relative):
    path = PurePosixPath(relative)
    if path.as_posix() != relative or path.parts[:1] != ("images",) or ".." in path.parts or "\\" in relative:
        raise IntakeError("image_path: dùng đường dẫn riêng trong images/ với dấu /")
    images = (root / "images").resolve()
    resolved = (root / path).resolve()
    if not images.is_relative_to(root) or not resolved.is_relative_to(images) or not resolved.is_file():
        raise IntakeError("image_path: tệp phải tồn tại và ở trong images/")
    return resolved


def fingerprints(path):
    with path.open("rb") as file:
        content = file.read(MAX_BYTES + 1)
    if not 0 < len(content) <= MAX_BYTES:
        raise IntakeError("ảnh phải lớn hơn 0 và không quá 8 MB")
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or getattr(image, "n_frames", 1) != 1:
                raise IntakeError("chỉ hỗ trợ ảnh tĩnh JPG, PNG và WebP")
            if image.width * image.height > MAX_PIXELS:
                raise IntakeError("ảnh vượt giới hạn 20 triệu pixel")
            oriented = ImageOps.exif_transpose(image)
            gray = oriented.convert("L")
            differences = gray.resize((9, 8), Image.Resampling.LANCZOS).get_flattened_data()
            averages = gray.resize((8, 8), Image.Resampling.LANCZOS).get_flattened_data()
            mean = sum(averages) / len(averages)
            dhash = sum((differences[y * 9 + x] > differences[y * 9 + x + 1]) << (y * 8 + x)
                        for y in range(8) for x in range(8))
            ahash = sum((value > mean) << bit for bit, value in enumerate(averages))
            return dict(sha256=sha256(content).hexdigest(), width=oriented.width, height=oriented.height,
                        dhash=f"{dhash:016x}", ahash=f"{ahash:016x}")
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError) as error:
        raise IntakeError("không thể giải mã tệp ảnh") from error


def validate_row(root, row):
    for name in ("image_id", "source_id", "source_group"):
        required_identifier(row[name], name)
    for name in ("source_reference", "rights_reference", "flower_type", "color", "material", "capture_conditions"):
        value = row[name]
        if not value or len(value) > 1000 or value.casefold() in {"unknown", "?", "tbd"}:
            raise IntakeError(f"{name}: cần ghi giá trị xác nhận hoặc ghi rõ not_applicable")
        if name in {"source_reference", "rights_reference", "capture_conditions"} and value == "not_applicable":
            raise IntakeError(f"{name}: cần ghi thông tin có thể đối chiếu")
    kind = row["image_kind"]
    if kind not in KINDS or row["split"] not in SPLITS:
        raise IntakeError("image_kind hoặc split không hợp lệ")
    products = row["expected_product_ids"].split(";") if row["expected_product_ids"] else []
    if len(products) != len(set(products)) or any(not PRODUCT_ID.fullmatch(value) for value in products):
        raise IntakeError("expected_product_ids: ghi các ID nguyên dương khác nhau, cách bằng dấu ;")
    domain, result = row["expected_domain"], row["expected_result"]
    if kind == "catalog":
        if (domain, result) != ("IN_DOMAIN", "REFERENCE") or not products:
            raise IntakeError("ảnh catalog cần IN_DOMAIN, REFERENCE và Product ID")
    elif result not in RESULTS.get(domain, ()):
        raise IntakeError("expected_domain và expected_result không tương thích")
    if result in {"REFERENCE", "MATCH"}:
        required_identifier(row["pattern_group"], "pattern_group")
        if any(row[name] == "not_applicable" for name in ("flower_type", "color", "material")):
            raise IntakeError("ảnh nhận diện cần nhãn loại hoa, màu sắc và vật liệu")
    elif products:
        raise IntakeError("chỉ ghi expected_product_ids cho REFERENCE hoặc MATCH")
    elif row["pattern_group"]:
        required_identifier(row["pattern_group"], "pattern_group")
    if kind == "derived":
        required_identifier(row["parent_image_id"], "parent_image_id")
    elif row["parent_image_id"]:
        raise IntakeError("chỉ ảnh derived được có ảnh gốc")
    return {**row, "expected_product_ids": [int(value) for value in products],
            **fingerprints(image_path(root, row["image_path"]))}


def near_duplicate(left, right):
    dhash = (int(left["dhash"], 16) ^ int(right["dhash"], 16)).bit_count()
    ahash = (int(left["ahash"], 16) ^ int(right["ahash"], 16)).bit_count()
    return dhash <= NEAR_DUPLICATE_DISTANCE and ahash <= NEAR_DUPLICATE_DISTANCE


def reject_leakage(rows, by_id):
    seen = {}
    grouped = {name: {} for name in ("source_id", "source_group", "pattern_group", "product_id")}
    split_rows = {split: [] for split in SPLITS}
    for row in rows:
        id_, split = row["image_id"], row["split"]
        fingerprint = row["sha256"]
        if fingerprint in seen:
            raise IntakeError(f"{id_}: trùng nội dung với {seen[fingerprint]}")
        seen[fingerprint] = id_
        keys = [(name, row[name]) for name in ("source_id", "source_group", "pattern_group") if row[name]]
        keys.extend(("product_id", product_id) for product_id in row["expected_product_ids"])
        for name, value in keys:
            other = grouped[name].setdefault(value, split)
            if split != other:
                raise IntakeError(f"{id_}: {name} {value} xuất hiện ở cả calibration và holdout")
        split_rows[split].append(row)
        if row["image_kind"] == "derived":
            parent = by_id.get(row["parent_image_id"])
            shared = ("split", "source_id", "source_group", "pattern_group")
            if (parent is None or parent["image_kind"] == "derived"
                    or any(parent[name] != row[name] for name in shared)):
                raise IntakeError(f"{id_}: ảnh derived cần ảnh gốc cùng split, nguồn và mẫu")
    for left in split_rows["calibration"]:
        for right in split_rows["holdout"]:
            if near_duplicate(left, right):
                raise IntakeError(f"{left['image_id']} và {right['image_id']}: ảnh nghi gần trùng khác split")


def validate_references(rows):
    references = {}
    for row in rows:
        if row["image_kind"] == "catalog":
            references.setdefault(row["pattern_group"], []).append(row)
    for row in rows:
        if row["expected_result"] != "MATCH":
            continue
        family = references.get(row["pattern_group"], ())
        if not family:
            raise IntakeError(f"{row['image_id']}: thiếu ảnh catalog của mẫu kỳ vọng")
        known = {product for ref in family for product in ref["expected_product_ids"]}
        if not set(row["expected_product_ids"]).issubset(known):
            raise IntakeError(f"{row['image_id']}: Product ID kỳ vọng ngoài catalog của mẫu")
        if row["image_kind"] == "independent" and any(
            row["source_id"] == ref["source_id"] or row["source_group"] == ref["source_group"]
            or near_duplicate(row, ref) for ref in family
        ):
            raise IntakeError(f"{row['image_id']}: ảnh independent phải khác nguồn chụp và ảnh catalog")


def inspect(root):
    labels, label_hash = read_labels(root)
    rows, by_id = [], {}
    for label in labels:
        id_ = label["image_id"]
        if id_ in by_id:
            raise IntakeError(f"image_id trùng: {id_}")
        try:
            row = validate_row(root, label)
        except IntakeError as error:
            raise IntakeError(f"{id_ or 'image_id trống'}: {error}") from error
        rows.append(row)
        by_id[id_] = row
    reject_leakage(rows, by_id)
    validate_references(rows)
    independent = Counter((row["split"], row["expected_result"]) for row in rows if row["image_kind"] == "independent")
    gaps = [f"{split}: thiếu ảnh independent với expected_result={result}"
            for split in sorted(SPLITS) for result in ("MATCH", "OUT_OF_DOMAIN") if independent[split, result] == 0]
    return {
        "format": 1,
        "status": "BLOCKED_DATA" if gaps else "READY_FOR_HUMAN_DATA_REVIEW",
        "gaps": gaps,
        "label_sha256": label_hash,
        "counts": dict(sorted(Counter(f"{row['split']}/{row['image_kind']}/{row['expected_result']}"
                                     for row in rows).items())),
        "images": sorted(rows, key=lambda row: row["image_id"]),
    }


def canonical(report):
    return (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "validate", "freeze", "verify"))
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--expected-sha256", help="SHA-256 đã lưu riêng cho manifest đóng băng")
    args = parser.parse_args()
    root = args.dataset.resolve()
    if args.expected_sha256 and args.action != "verify":
        parser.error("--expected-sha256 chỉ dùng với verify")
    try:
        if args.action == "init":
            initialize(root)
            print(root / "manifest.csv")
            return 0
        report = inspect(root)
        manifest_path = root / "frozen-manifest.json"
        if args.action == "freeze":
            if report["gaps"]:
                raise IntakeError("BLOCKED_DATA: " + "; ".join(report["gaps"]))
            exclusive_write(manifest_path, canonical(report))
        if args.action in {"freeze", "verify"}:
            frozen = manifest_path.read_bytes()
            digest = sha256(frozen).hexdigest()
            if frozen != canonical(report) or (args.expected_sha256 and digest != args.expected_sha256):
                raise IntakeError("manifest hoặc ảnh đã đổi so với bản đóng băng")
            print(f"{digest}  {manifest_path.name}")
        print(json.dumps({key: value for key, value in report.items() if key != "images"}, ensure_ascii=False))
        return 0 if not report["gaps"] else 2
    except (OSError, IntakeError) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
