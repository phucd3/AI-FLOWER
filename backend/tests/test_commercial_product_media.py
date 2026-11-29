from app.services.product_media import canonical_product_images, save_product_image


def test_content_addressed_upload_and_legacy_aliases_leave_files_intact(tmp_path):
    cover = save_product_image(tmp_path, 1, ".png", b"same photo")
    assert cover == save_product_image(tmp_path, 1, ".png", b"same photo")
    assert cover != save_product_image(tmp_path, 2, ".png", b"same photo")
    old = "a" * 32 + ".png"
    alternate = "b" * 32 + ".png"
    (tmp_path / old).write_bytes(b"same photo")
    (tmp_path / alternate).write_bytes(b"alternate photo")
    origin = "https://pilot.example.org"
    legacy = f"{origin}/media/{old}?_cache=123"
    unrelated = f"https://cdn.example.org/media/{old}"
    answer = canonical_product_images(tmp_path, [origin], cover, [legacy],
                                      [[legacy], [f"/media/{alternate}"], [unrelated]])
    assert answer == (cover, [cover], [[], [f"/media/{alternate}"], [unrelated]])
    assert (tmp_path / old).exists() and (tmp_path / alternate).exists()
    assert not list(tmp_path.glob(".image-*"))
