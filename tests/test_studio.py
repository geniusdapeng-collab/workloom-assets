"""Studio acceptance tests. All inputs are generated in memory from test geometry and tones."""

import io
import json
import struct
import subprocess
import wave
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

import numpy as np
import pytest
from PIL import Image, ImageDraw

from assets.studio import catalog, run
from assets.studio.diffusion import model_hash


def photo(x=35, size=(140, 128), ink="#692522", fill="white"):
    image = Image.new("RGBA", size, fill)
    draw = ImageDraw.Draw(image)
    draw.rectangle((x, 41, x + 57, 90), fill=ink)
    draw.rectangle((x + 10, 51, x + 42, 77), fill="white")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def decode(artifact):
    return Image.open(io.BytesIO(artifact["data"])).convert("RGBA")


def tone(rate=16000, channels=1, freq=330):
    out = io.BytesIO()
    t = np.arange(rate) / rate
    signal = (28000 * np.sin(t * freq * 2 * np.pi)).astype("<i2")
    with wave.open(out, "wb") as source:
        source.setnchannels(channels)
        source.setsampwidth(2)
        source.setframerate(rate)
        source.writeframes(np.repeat(signal, channels).tobytes())
    return out.getvalue()


@pytest.mark.parametrize("theme", ["sci-fi", "city", "mountain", "rural", "festival"])
def test_scene_uses_one_geometry_and_different_cameras(theme):
    opts = {
        "width": 208,
        "height": 168,
        "theme": theme,
        "views": ["front", "reverse"],
        "times": ["day", "night"],
        "depth": True,
    }
    outputs = run("scene", opts, [])
    assert len(outputs) == 8
    assert len({r["meta"]["geometryHash"] for r in outputs}) == 1
    assert all(r["meta"]["inputHashes"] == [] for r in outputs)
    day, depth, night, night_depth, reverse = outputs[:5]
    assert depth["role"] == "depth" and depth["data"] == night_depth["data"]
    assert len(np.unique(np.asarray(decode(depth))[:, :, 0])) > 30
    assert day["meta"]["projection"] == night["meta"]["projection"]
    assert day["meta"]["projection"] != reverse["meta"]["projection"]
    assert np.asarray(decode(day)).mean() > np.asarray(decode(night)).mean()
    assert not np.array_equal(np.fliplr(np.asarray(decode(day))), np.asarray(decode(reverse)))
    json.dumps([r["meta"] for r in outputs], allow_nan=False)


def test_day_night_continuity_and_independent_repair():
    opts = {"width": 480, "height": 340, "views": ["front", "side"], "times": ["day", "night"]}
    first = run("scene", opts, [])
    rework = run("scene", {**opts, "views": ["side"], "times": ["night"]}, [])
    assert rework[0]["data"] == first[3]["data"]
    inspection = run(
        "inspect",
        {
            "views": ["front", "front", "side", "side"],
            "times": ["day", "night"] * 2,
            "requiredViews": ["front", "side", "reverse"],
        },
        [f["data"] for f in first],
    )[0]["meta"]
    assert len(inspection["pairs"]) == 2
    assert all(pair["overlap"] > 0.62 for pair in inspection["pairs"])
    assert inspection["gaps"] == ["reverse"]
    assert inspection["reviewRequired"]


def test_custom_layout_shared_across_glb_and_orthographic_camera():
    layout = [
        {"id": "floor", "size": [6, 0.15, 4], "center": [0, 0.1, 0]},
        {"id": "antenna", "shape": "cylinder", "size": [0.2, 1.7, 0.2], "center": [1, 1, 0]},
        {
            "id": "lamp",
            "shape": "sphere",
            "size": [0.44, 0.44, 0.44],
            "center": [1, 2, 0],
            "color": "#ffe39c",
        },
    ]
    params = {"model": "station", "layout": layout}
    glb = run("model3d", params, [])[0]
    scene = run("scene", {"layout": layout, "views": ["front"], "width": 180, "height": 142}, [])[0]
    assert glb["meta"]["anchors"]["lamp"] == [1, 2, 0]
    assert scene["meta"]["geometryHash"] == glb["meta"]["geometryHash"]
    with pytest.raises(ValueError, match="重复"):
        run("scene", {"layout": layout * 2}, [])
    with pytest.raises(ValueError, match="设计框"):
        run("scene", {"layout": [{"id": "far", "size": [1, 1, 1], "center": [4, 0, 0]}]}, [])


@pytest.mark.parametrize("model", ["character", "station", "kettle"])
def test_glb_buffers_and_turntable(model):
    artifact = run("model3d", {"model": model}, [])[0]
    blob = artifact["data"]
    magic, version, total, jlen, jtag = struct.unpack_from("<4sIII4s", blob)
    assert (magic, version, total, jtag) == (b"glTF", 2, len(blob), b"JSON")
    doc = json.loads(blob[20 : 20 + jlen])
    blen, btag = struct.unpack_from("<I4s", blob, 20 + jlen)
    assert btag == b"BIN\0" and blen == len(blob) - 28 - jlen
    assert doc["buffers"] == [{"byteLength": blen}]
    positions, normals, colors = np.frombuffer(blob, dtype="<f4", offset=28 + jlen).reshape(
        3, -1, 3
    )
    assert len(positions) == 3 * artifact["meta"]["triangles"]
    assert np.isfinite(positions).all() and np.allclose(np.linalg.norm(normals, axis=1), 1)
    assert 0 <= colors.min() <= colors.max() <= 1
    turn = run("turntable", {"model": model, "frames": 4, "width": 180, "height": 180}, [])
    assert all(item["meta"]["geometryHash"] == artifact["meta"]["geometryHash"] for item in turn)
    assert [f["meta"]["camera"]["yaw"] for f in turn] == [0, 90, 180, 270]
    assert len({f["data"] for f in turn}) == 4


def test_expression_pose_and_custom_performance():
    options = {
        "width": 200,
        "height": 256,
        "expressions": ["smile", "surprise"],
        "views": ["front", "side"],
        "poses": ["stand", "wave"],
        "transparent": True,
    }
    rendered = run("character", options, [])
    assert len(rendered) == 8
    assert len({r["meta"]["geometryHash"] for r in rendered}) == 4
    assert all(decode(r).getchannel("A").getextrema() == (0, 255) for r in rendered)
    plain, raised = [
        run("pose", {"leftArm": arm, "width": 180, "height": 224}, [])[0]["meta"]["anchors"]
        for arm in (0, 140)
    ]
    assert plain["leftHand"][1] < raised["leftHand"][1]
    assert plain["rightHand"] == raised["rightHand"]
    assert plain["badge"] == raised["badge"]


def test_crop_protection_and_unit_mark():
    src = photo()
    params = {"mode": "detail", "box": [0.1, 0.1, 0.8, 0.8], "protect": [[0.35, 0.4, 0.1, 0.1]]}
    detail = run("derive", params, [src])[0]
    box = detail["meta"]["boxPixels"]
    assert decode(detail).tobytes() == Image.open(io.BytesIO(src)).crop(box).tobytes()
    assert detail["meta"]["inputHashes"] == [sha256(src).hexdigest()]
    marked = run("derive", {"mode": "scale", "lengthMm": 350}, [src])[0]
    assert marked["meta"]["mmPerPixel"] == 2.5 and marked["meta"]["calibration"] == "user-provided"
    assert run("derive", {**params, "mode": "annotate"}, [src])[0]["role"] == "annotate"
    with pytest.raises(ValueError, match="保护区"):
        run("derive", {**params, "box": [0, 0, 0.2, 0.2]}, [src])
    with pytest.raises(ValueError, match="保护区"):
        run("derive", {"mode": "annotate", "protect": [[0, 0, 0.1, 0.1]]}, [src])


def test_matte_preserves_interior_and_original():
    src = photo()
    fg, mask = run("derive", {"mode": "cutout"}, [src])
    assert decode(fg).getpixel((0, 0))[-1] == 0
    assert decode(fg).getpixel((57, 58)) == (255, 255, 255, 255)
    assert np.array_equal(np.asarray(decode(fg))[:, :, 3], np.asarray(decode(mask))[:, :, 0])
    back = run("derive", {"mode": "white"}, [fg["data"]])[0]
    assert decode(back).tobytes() == Image.open(io.BytesIO(src)).tobytes()


def test_composite_foreground_background_and_shadows():
    backdrop = photo(71)
    foreground = photo(17, ink="#222299")
    layers = [{"x": 0.1, "y": 0.2, "scale": 0.4, "protect": [[0.19, 0.42, 0.10, 0.1]]}]
    params = {"layers": layers, "shadow": 0.46, "protect": [[0.7, 0.7, 0.12, 0.10]]}
    result = run("composite", params, [backdrop, foreground])
    assert [f["role"] for f in result] == [
        "composite",
        "difference",
        "shadow-1",
        "layer-1",
        "mask-1",
    ]
    assert result[0]["meta"]["protectedPixelsChanged"] == 0
    assert decode(result[0]).getpixel((105, 99)) == Image.open(io.BytesIO(backdrop)).getpixel(
        (105, 99)
    )
    with pytest.raises(ValueError, match="遮挡"):
        run("composite", {**params, "protect": [[0.2, 0.3, 0.1, 0.2]]}, [backdrop, foreground])
    with pytest.raises(ValueError, match="遮挡"):
        run("composite", {**params, "layers": layers * 2}, [backdrop, foreground, photo(60)])


def test_contact_sheet_does_not_double_count_or_hide_low_resolution():
    records = run(
        "inspect",
        {
            "views": ["hero", "back", "top"],
            "requiredViews": ["hero", "top", "back"],
            "minWidth": 110,
        },
        [photo(), photo(), photo(size=(100, 100))],
    )[0]["meta"]
    assert records["checks"][1]["samePixelsAs"] == 0
    assert records["checks"][2]["issues"] == ["RESOLUTION"]
    assert records["gaps"] == ["back", "top"]


def test_lk_tracks_motion_and_reports_lost_points():
    frames = [photo(x) for x in [35, 41, 46]]
    info = run("motion", {"markers": [[35 / 139, 41 / 127], [0.01, 0.01]], "fps": 10}, frames)[0][
        "meta"
    ]
    end = info["frames"][-1]
    assert end["seconds"] == 0.2
    assert end["points"][0] == pytest.approx([46 / 139, 41 / 127], abs=0.003)
    assert end["points"][1] is None and info["lost"] == [1]
    with pytest.raises(ValueError, match="初始点"):
        run("motion", {"markers": [[0.01, 0.01]]}, frames)


def test_mastering_stereo_mixed_trim_limit():
    params = {
        **catalog()["sound"]["example"],
        "startMs": 50,
        "endMs": 800,
        "room": 0.5,
        "gainDb": 17,
        "peakDb": -6,
        "bedDb": -12,
    }
    master = run("sound", params, [tone(), tone(channels=2, freq=1123)])[0]
    assert master["meta"]["tracks"] == 2 and master["meta"]["limiterDb"] < 0
    with wave.open(io.BytesIO(master["data"]), "rb") as source:
        assert source.getnframes() == 12000 and source.getnchannels() == 2
        pcm = np.frombuffer(source.readframes(12000), "<i2")
    assert 16000 < np.abs(pcm).max() < 16500 and pcm[0] == pcm[-1] == 0
    with pytest.raises(ValueError, match="采样率"):
        run("sound", {}, [tone(), tone(8000)])
    with pytest.raises(ValueError):
        run("sound", {}, [tone()[:-8]])


@pytest.mark.parametrize(
    ("op", "params", "inputs"),
    [
        ("bad-method", {}, []),
        ("scene", {"views": []}, []),
        ("scene", {"times": ["day", "day"]}, []),
        ("character", {"seed": True}, []),
        ("character", {"width": 1537}, []),
        ("pose", {"mouth": float("nan")}, []),
        ("turntable", {"frames": 25}, []),
        ("turntable", {"frames": 24, "width": 1536, "height": 1536}, []),
        ("pose", {"leftArm": -1}, []),
        ("scene", {"callback": "file"}, []),
        ("derive", {"box": [0.9, 0.2, 0.2, 0.3]}, [photo()]),
        ("derive", {"box": [1, 0, 1e-25, 1]}, [photo()]),
        ("composite", {"layers": []}, [photo(), photo()]),
        ("motion", {"markers": []}, [photo(), photo()]),
        ("derive", {}, [b"not a picture"]),
        ("inspect", {}, []),
        ("motion", {}, [b"small"] * 49),
        ("sound", {}, [b"not wav"]),
        ("diffusion", {"prompt": "a", "directory": "user-input"}, []),
    ],
)
def test_unknown_malformed_or_unbounded(op, params, inputs):
    with pytest.raises(ValueError):
        run(op, params, inputs)


def test_independent_concurrent_recipes():
    args = {"theme": "rural", "views": ["front"], "width": 128, "height": 128}
    with ThreadPoolExecutor(3) as pool:
        results = list(
            pool.map(lambda n: run("scene", {**args, "seed": n}, [])[0]["data"], [11, 17, 11])
        )
    assert results[0] == results[2] and results[0] != results[1]


def test_model_route_isolated_and_off_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("ASSETS_DIFFUSION_DIR", raising=False)
    assert not catalog()["diffusion"]["configured"]
    with pytest.raises(ValueError, match="未配置"):
        run("diffusion", {"prompt": "deep forest"}, [])
    (tmp_path / "model_index.json").write_text("{}")
    expected = model_hash(tmp_path)
    monkeypatch.setenv("ASSETS_DIFFUSION_DIR", str(tmp_path))
    monkeypatch.setenv("ASSETS_DIFFUSION_SHA256", expected)
    monkeypatch.setenv("SHOULD_NOT_PASS", "private")

    def timeout(args, **kwargs):
        assert "SHOULD_NOT_PASS" not in kwargs["env"]
        assert "deep forest" not in args
        assert json.loads(kwargs["input"])["modelHash"] == expected
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        raise subprocess.TimeoutExpired(args, 300)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ValueError, match="终止"):
        run("diffusion", {"prompt": "deep forest"}, [])
    (tmp_path / "changed").write_text("changed")
    assert expected != model_hash(tmp_path)
