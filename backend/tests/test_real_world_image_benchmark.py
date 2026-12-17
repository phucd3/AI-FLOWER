import csv
from hashlib import sha256
from pathlib import Path
import random
import subprocess
import sys

from PIL import Image
import pytest

import real_world_image_benchmark as benchmark


def sample(root, id_, seed, **labels):
    relative = f"images/{id_}.png"
    rng = random.Random(seed)
    data = bytes(rng.randrange(256) for _ in range(64 * 64 * 3))
    Image.frombytes("RGB", (64, 64), data).save(root / relative)
    return dict(
        image_id=id_, image_path=relative, image_kind="independent", parent_image_id="",
        source_id=f"source-{id_}", source_group=f"capture-{id_}",
        source_reference="TEST fixture", rights_reference="TEST fixture rights",
        pattern_group="", expected_product_ids="", flower_type="not_applicable",
        color="not_applicable", material="not_applicable", capture_conditions="TEST synthetic noise",
        expected_domain="OUT_OF_DOMAIN", expected_result="OUT_OF_DOMAIN", split="holdout",
    ) | labels


def labels(root, rows):
    with (root / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=benchmark.FIELDS)
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def dataset(tmp_path):
    root = tmp_path / "dataset"
    benchmark.initialize(root)
    return root


def cli(dataset, action, *options):
    return subprocess.run([sys.executable, str(Path(benchmark.__file__)), action, str(dataset), *options],
                          capture_output=True, encoding="utf-8", check=False)


def complete_labels(root):
    rows = []
    for index, split in enumerate(("calibration", "holdout")):
        commercial = dict(pattern_group=f"pattern-{index}", expected_product_ids=str(index + 1),
                          flower_type="Cúc", color="Trắng", material="Tươi",
                          expected_domain="IN_DOMAIN", split=split)
        rows.extend([
            sample(root, f"ref-{index}", index + 1, image_kind="catalog", expected_result="REFERENCE", **commercial),
            sample(root, f"query-{index}", index + 11, expected_result="MATCH", **commercial),
            sample(root, f"negative-{index}", index + 21, split=split),
        ])
    return rows


def test_empty_intake_is_blocked_and_does_not_freeze(dataset):
    assert (dataset / "images").is_dir()
    result = cli(dataset, "validate")
    assert result.returncode == 2 and "BLOCKED_DATA" in result.stdout
    assert cli(dataset, "freeze").returncode == 2
    assert not (dataset / "frozen-manifest.json").exists()


def test_freeze_integrity_and_no_overwrite(dataset):
    rows = complete_labels(dataset)
    labels(dataset, rows)
    assert cli(dataset, "freeze").returncode == 0
    path = dataset / "frozen-manifest.json"
    digest = sha256(path.read_bytes()).hexdigest()
    assert cli(dataset, "verify", "--expected-sha256", digest).returncode == 0
    assert cli(dataset, "freeze").returncode == 2
    assert cli(dataset, "verify", "--expected-sha256", "a" * 64).returncode == 2
    rows[-1]["capture_conditions"] = "Updated after freeze"
    labels(dataset, rows)
    assert cli(dataset, "verify").returncode == 2
    assert sha256(path.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("field", ["pattern_group", "source_id", "source_group", "expected_product_ids"])
def test_cross_split_group_and_product_leakage(dataset, field):
    rows = complete_labels(dataset)
    rows[3][field] = rows[0][field]
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="calibration và holdout"):
        benchmark.inspect(dataset)


def test_cross_split_reencoding_leakage(dataset):
    rows = complete_labels(dataset)
    original = dataset / rows[2]["image_path"]
    alternate = dataset / rows[5]["image_path"]
    with Image.open(original) as photo:
        photo.save(alternate, compress_level=0)
    assert original.read_bytes() != alternate.read_bytes()
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="gần trùng"):
        benchmark.inspect(dataset)


def test_duplicate_file_and_external_path(dataset):
    rows = complete_labels(dataset)
    rows[-1]["image_path"] = rows[2]["image_path"]
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="trùng nội dung"):
        benchmark.inspect(dataset)
    rows[-1]["image_path"] = "images/../manifest.csv"
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="đường dẫn riêng"):
        benchmark.inspect(dataset)


def test_derivative_cannot_replace_an_independent_holdout_match(dataset):
    rows = complete_labels(dataset)
    parent = rows[3]
    rows[4].update(image_kind="derived", parent_image_id=parent["image_id"],
                   source_group=parent["source_group"], source_id=parent["source_id"])
    labels(dataset, rows)
    report = benchmark.inspect(dataset)
    assert report["status"] == "BLOCKED_DATA"
    assert report["gaps"] == ["holdout: thiếu ảnh independent với expected_result=MATCH"]
    rows[4]["source_group"] = "different-group"
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="cùng split, nguồn và mẫu"):
        benchmark.inspect(dataset)


def test_independent_image_requires_own_capture_and_authorized_catalog_offer(dataset):
    rows = complete_labels(dataset)
    rows[4]["source_group"] = rows[3]["source_group"]
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="khác nguồn chụp"):
        benchmark.inspect(dataset)
    rows[4]["source_group"] = "separate-capture"
    rows[4]["expected_product_ids"] = "42"
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="ngoài catalog"):
        benchmark.inspect(dataset)


def test_rejects_missing_rights_domain_result_conflict_and_bad_image(dataset):
    rows = complete_labels(dataset)
    rows[-1]["rights_reference"] = ""
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="rights_reference"):
        benchmark.inspect(dataset)
    rows[-1].update(rights_reference="consent-fixture", expected_result="MATCH")
    labels(dataset, rows)
    with pytest.raises(benchmark.IntakeError, match="không tương thích"):
        benchmark.inspect(dataset)
    rows[-1]["expected_result"] = "OUT_OF_DOMAIN"
    labels(dataset, rows)
    (dataset / rows[-1]["image_path"]).write_bytes(b"not an image")
    with pytest.raises(benchmark.IntakeError, match="giải mã"):
        benchmark.inspect(dataset)
