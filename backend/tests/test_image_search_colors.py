from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from app.services.image_search_service import MAX_IMAGE_BYTES, ImageSearchError, analyze_flower_palette, prepare_model_image


def png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_flat_colours_are_detected_confidently():
    cases = [
        ((220, 40, 60), "Đỏ"),
        ((250, 205, 60), "Vàng"),
        ((245, 175, 195), "Hồng"),
        ((150, 70, 190), "Tím"),
    ]
    for color, expected in cases:
        palette = analyze_flower_palette(png(Image.new("RGB", (240, 240), color)), "image/png")
        assert palette["primary"] == expected, palette
        assert palette["confidence"] > 0.9


def test_white_background_does_not_hide_the_flower_tone():
    """The old mean-based detector called this 'Trắng' because the studio backdrop won."""
    image = Image.new("RGB", (400, 400), (252, 250, 247))
    draw = ImageDraw.Draw(image)
    draw.ellipse((120, 120, 280, 280), fill=(205, 45, 70))
    draw.ellipse((170, 170, 230, 230), fill=(250, 200, 60))
    palette = analyze_flower_palette(png(image), "image/png")
    assert palette["primary"] == "Đỏ"
    assert palette["confidence"] >= 0.5


def test_green_foliage_is_not_reported_as_the_flower_tone():
    image = Image.new("RGB", (400, 400), (96, 138, 72))
    draw = ImageDraw.Draw(image)
    for cx, cy, color in [(150, 150, (225, 90, 130)), (250, 170, (240, 150, 175)), (200, 240, (235, 100, 120))]:
        draw.ellipse((cx - 45, cy - 45, cx + 45, cy + 45), fill=color)
    palette = analyze_flower_palette(png(image), "image/png")
    assert palette["primary"] != "Xanh"
    assert set(palette["colors"]) & {"Hồng", "Đỏ"}


def test_uncertain_images_are_reported_honestly():
    dark = analyze_flower_palette(png(Image.new("RGB", (240, 240), (22, 20, 26))), "image/png")
    assert dark["primary"] is None
    assert dark["colors"] == []
    grey = analyze_flower_palette(png(Image.new("RGB", (240, 240), (238, 236, 234))), "image/png")
    assert grey["primary"] == "Trắng"
    assert grey["confidence"] < 0.6


def test_upload_validation_keeps_the_same_error_codes():
    with pytest.raises(ImageSearchError) as invalid_type:
        analyze_flower_palette(b"not-an-image", "text/plain")
    assert invalid_type.value.code == "INVALID_MEDIA_TYPE"

    with pytest.raises(ImageSearchError) as empty:
        analyze_flower_palette(b"", "image/jpeg")
    assert empty.value.code == "EMPTY_IMAGE"

    with pytest.raises(ImageSearchError) as broken:
        analyze_flower_palette(b"broken", "image/jpeg")
    assert broken.value.code == "INVALID_IMAGE"


@pytest.mark.parametrize(("format_name", "content_type"), [
    ("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp"),
])
def test_prepare_model_image_reencodes_static_formats_as_bounded_jpeg(format_name, content_type):
    source = Image.new("RGB", (900, 450), "#b83255")
    exif = Image.Exif()
    exif[270] = "Test image description"
    raw = BytesIO()
    source.save(raw, format=format_name, exif=exif)
    result = prepare_model_image(raw.getvalue(), content_type)
    with Image.open(BytesIO(result)) as output:
        assert (output.format, output.mode, output.size) == ("JPEG", "RGB", (768, 384))
        assert not output.getexif()
        output.load()


@pytest.mark.parametrize(("format_name", "content_type"), [
    ("PNG", "image/png"), ("WEBP", "image/webp"), ("GIF", "image/gif"),
])
def test_prepare_model_image_rejects_animation(format_name, content_type):
    first = Image.new("RGB", (24, 24), "red")
    second = Image.new("RGB", first.size, "blue")
    raw = BytesIO()
    first.save(raw, format_name, save_all=True, append_images=[second], duration=100, loop=0)
    with Image.open(BytesIO(raw.getvalue())) as animated:
        assert getattr(animated, "n_frames", 1) == 2
    with pytest.raises(ImageSearchError) as caught:
        prepare_model_image(raw.getvalue(), content_type)
    assert caught.value.code == "INVALID_IMAGE"


@pytest.mark.parametrize("raw", [b"not an image", b"\xff\xd8\xff\xe0\x00"])
def test_prepare_model_image_rejects_corrupt_input(raw):
    with pytest.raises(ImageSearchError) as caught:
        prepare_model_image(raw, "image/jpeg")
    assert caught.value.code == "INVALID_IMAGE"


def test_prepare_model_image_rejects_format_mismatch():
    with pytest.raises(ImageSearchError) as caught:
        prepare_model_image(png(Image.new("RGB", (24, 24))), "image/jpeg")
    assert caught.value.code == "INVALID_IMAGE"


def test_prepare_model_image_preserves_byte_limit():
    with pytest.raises(ImageSearchError) as caught:
        prepare_model_image(b"x" * (MAX_IMAGE_BYTES + 1), "image/jpeg")
    assert caught.value.code == "IMAGE_TOO_LARGE"


def test_prepare_model_image_preserves_pixel_limit_before_resize():
    raw = png(Image.new("1", (5001, 4000)))
    assert len(raw) < MAX_IMAGE_BYTES
    with pytest.raises(ImageSearchError) as caught:
        prepare_model_image(raw, "image/png")
    assert caught.value.code == "INVALID_IMAGE"
