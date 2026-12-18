"""Regression for a 21 MP landscape, generated locally for this test."""

import io

import pytest
from PIL import Image, ImageDraw

from assets.studio import run


def test_high_resolution_crop_uses_native_pixels_only():
    src = Image.new("RGB", (5610, 3812), "#abcdef")
    draw = ImageDraw.Draw(src)
    draw.line((2850, 0, 2850, 3811), fill="white", width=1)
    stream = io.BytesIO()
    src.save(stream, format="PNG")
    src.close()
    inputs = [stream.getvalue()]
    options = {"mode": "crop", "box": [0.5, 0, 0.5, 1], "protect": [[0.5, 0.1, 0.25, 0.4]]}
    result = run("derive", options, inputs)[0]
    with Image.open(io.BytesIO(result["data"])) as image:
        assert image.size == (2805, 3812)
        assert image.getpixel((45, 1100)) == (255, 255, 255)
        assert image.getpixel((46, 1100)) == (171, 205, 239)
    with pytest.raises(ValueError, match="保护区"):
        run("derive", {**options, "protect": [[0, 0, 0.4, 0.5]]}, inputs)
    for mode in ("white", "cutout", "annotate"):
        with pytest.raises(ValueError, match="超限"):
            run("derive", {"mode": mode}, inputs)
    with pytest.raises(ValueError, match="超限"):
        run("composite", {"layers": [{}]}, inputs * 2)
