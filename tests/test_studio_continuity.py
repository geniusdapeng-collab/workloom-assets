"""Diagnostic counterexamples for motion transfer and continuity."""

import io
import json
import math
from copy import deepcopy

import numpy as np
import pytest
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from assets.studio import check_continuity, run
from assets.studio.continuity import edge_scores
from assets.studio.retarget import KEY

POINTS = [(154, 44), (175, 83), (183, 131), (85, 44), (68, 86), (59, 128)]


def encode(image, track=None):
    out = io.BytesIO()
    info = PngInfo()
    if track is not None:
        info.add_text(KEY, json.dumps(track))
    image.save(out, "PNG", pnginfo=info)
    return out.getvalue()


def capture():
    frames = []
    for t in range(5):
        image = Image.new("RGB", (240, 180), "#0e2245")
        draw = ImageDraw.Draw(image)
        for index, (x, y) in enumerate(POINTS):
            if index == 2:
                x += t * 9
                y -= t * 6
            draw.rectangle((x - 5, y - 5, x + 5, y + 5), fill="white")
            draw.rectangle((x, y, x + 4, y + 4), fill="black")
        frames.append(encode(image))
    return frames


def test_replay_and_motion_reference_share_the_same_binding():
    frames = capture()
    markers = [[x / 239, y / 179] for x, y in POINTS]
    recording = run("motion", {"markers": markers}, frames)[0]
    assert not recording["meta"]["lost"]
    params = {"fps": 20, "width": 160, "height": 180, "transparent": True}
    direct = run("retarget", {**params, "markers": markers}, frames)
    replay = run("retarget", params, [recording["data"]])
    assert len(replay) == len(frames)
    assert [r["data"] for r in direct] == [r["data"] for r in replay]
    assert replay[0]["meta"]["angles"]["leftForearm"] < 15
    assert replay[-1]["meta"]["angles"]["leftForearm"] > 55
    assert replay[-1]["meta"]["seconds"] == 0.2
    assert replay[0]["data"] != replay[-1]["data"]
    for frame in replay:
        a = frame["meta"]["anchors"]
        assert math.dist(a["leftShoulder"], a["leftElbow"]) == pytest.approx(
            math.hypot(0.273, 0.063), abs=0.0001
        )
        assert math.dist(a["leftElbow"], a["leftWrist"]) == pytest.approx(0.268, abs=0.0001)
        assert a["badge"] == replay[0]["meta"]["anchors"]["badge"]


def test_rebinding_and_lost_or_corrupt_skeletons():
    base = Image.new("RGB", (240, 180))
    points = [[x / 239, y / 179] for x, y in POINTS]
    data = encode(base, [points, points, points[:-1] + [None]])
    with pytest.raises(ValueError, match="关节丢失"):
        run("retarget", {}, [data])
    # Recover only a verified interval, preserving original frame numbers.
    replay = run("retarget", {"frames": 2, "width": 140, "height": 152}, [data])
    assert replay[-1]["meta"]["sourceFrame"] == 1
    with pytest.raises(ValueError, match="不同标记点"):
        run("retarget", {"rig": [0] * 6}, [data])
    with pytest.raises(ValueError, match="左右肩"):
        run("retarget", {"frames": 2, "rig": [3, 4, 5, 0, 1, 2]}, [data])
    with pytest.raises(ValueError, match="轨迹坐标"):
        run("retarget", {}, [encode(base, [points, points[:-1] + [[1, 2]]])])
    with pytest.raises(ValueError, match="轨迹图"):
        run("retarget", {}, [encode(base)])


def marks(dx=0, bg=25, ink=250):
    image = Image.new("L", (160, 160), bg)
    pen = ImageDraw.Draw(image)
    pen.polygon([(47 + dx, 73), (66 + dx, 55), (87 + dx, 93), (51 + dx, 85)], fill=ink)
    pen.line((53 + dx, 85, 79 + dx, 78), width=4, fill=bg)
    return encode(image)


def test_lighting_anchor_and_alignment_counterexamples():
    params = {
        "views": ["front", "front"],
        "times": ["night", "day"],
        "anchors": {"front": {"edge": [0.375, 0.5], "plain": [0.8, 0.2]}},
    }
    pair = run("inspect", params, [marks(), marks(10, bg=105)])[0]["meta"]["pairs"][0]
    assert pair["dayMinusNight"] > 40 and "CHECK_DAY_NIGHT" not in pair["issues"]
    assert "ANCHOR_DRIFT" in pair["issues"] and "ANCHOR_UNCERTAIN" in pair["issues"]
    assert pair["anchors"][0]["delta"][0] == pytest.approx(10 / 160)
    assert pair["anchors"][1]["confidence"] is None
    reversed_light = run("inspect", params, [marks(bg=155), marks()])[0]["meta"]["pairs"][0]
    assert "CHECK_DAY_NIGHT" in reversed_light["issues"]
    assert reversed_light["anchors"][0]["state"] == "stable"
    same_time = run("inspect", {**params, "times": ["day"] * 2}, [marks(), marks(bg=110)])[0][
        "meta"
    ]
    assert "EXPOSURE_DRIFT" in same_time["checks"][1]["issues"]
    assert same_time["reviewRequired"] is True


def test_same_geometry_between_cameras_and_drift_detection():
    params = {"width": 224, "height": 180, "theme": "rural", "views": ["front", "reverse", "side"]}
    frames = run("scene", params, [])
    metadata = [r["meta"] for r in frames]
    output = run("inspect", {"views": params["views"]}, [r["data"] for r in frames])
    report = check_continuity(deepcopy(output), metadata)[0]["meta"]
    assert report["worldStatus"] == "stable"
    assert max(row["anchors"]["door"]["screen"] for row in report["worldChecks"]) < 0.0001
    changed = deepcopy(metadata)
    changed[1]["anchors"]["door"][0] += 0.4
    changed[1]["projection"]["door"][0] += 0.04
    changed[2]["anchors"] = {}
    changed[2]["structureHash"] = "altered"
    report = check_continuity(deepcopy(output), changed)[0]["meta"]
    assert report["worldStatus"] == "review"
    assert {"WORLD_DRIFT", "PROJECTION_DRIFT"} <= set(report["checks"][1]["issues"])
    assert {"MISSING_ANCHOR", "GEOMETRY_CHANGED"} <= set(report["checks"][2]["issues"])
    verify = check_continuity(deepcopy(output), [{}, None, {}])[0]["meta"]
    assert verify["worldStatus"] == "unavailable"
    json.dumps(report, allow_nan=False)


def test_nearby_corner_snap_and_preservation_of_heading():
    frames = capture()
    coarse = [[(x + 2) / 239, (y + 2) / 179] for x, y in POINTS]
    record = run("motion", {"markers": coarse, "snapRadius": 4}, frames)[0]
    bound = record["meta"]["frames"][0]["points"]
    assert bound != coarse
    assert not record["meta"]["lost"]
    assert all(math.dist(a, b) < 0.035 for a, b in zip(bound, coarse))


def test_flat_candidates_and_tied_edges_have_no_unique_winner():
    patch = np.arange(21 * 21, dtype=np.float32).reshape((21, 21)) % 13
    candidates = np.zeros((85, 85), dtype=np.float32)
    assert np.all(edge_scores(candidates, patch) == -1)
    candidates[10:31, 10:31] = 2 * patch + 100
    candidates[45:66, 50:71] = 3 * patch + 5
    scores = edge_scores(candidates, patch)
    assert np.isfinite(scores).all()
    assert scores[10, 10] == pytest.approx(1)
    assert scores[45, 50] == pytest.approx(1)
    assert scores[60, 0] == -1
    assert np.all(edge_scores(candidates, np.zeros_like(patch)) == -1)


@pytest.mark.parametrize("offset", [-10, 0, 10])
def test_anchor_motion_independent_of_lighting(offset):
    params = {"views": ["front", "front"], "anchors": {"front": {"edge": [0.375, 0.5]}}}
    for background in (15, 75, 155, 205):
        meta = run("inspect", params, [marks(bg=155), marks(offset, bg=background)])[0]["meta"]
        anchor = meta["pairs"][0]["anchors"][0]
        assert anchor["state"] == ("drift" if offset else "stable")
        assert anchor["delta"] == pytest.approx([offset / 160, 0])
