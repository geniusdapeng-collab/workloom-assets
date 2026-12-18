"""Independent photometric, image-space and world-space checks for scene sets."""

import math

import cv2
import numpy as np

from .common import ensure, number
from .geometry import frame


def thresholds(params):
    anchors = params.get("anchors", {})
    ensure(type(anchors) is dict and len(anchors) <= 24, "请按视角指定待核对的锚点")
    for view, points in anchors.items():
        ensure(
            type(view) is str and type(points) is dict and 0 < len(points) <= 12,
            "同一视角可选 1–12 个锚点",
        )
        for label, point in points.items():
            ensure(
                type(label) is str
                and 0 < len(label) <= 60
                and type(point) is list
                and len(point) == 2,
                "锚点需要名称和归一化坐标",
            )
            for value in point:
                number(value, 0, 1, "锚点坐标")
    return {
        "anchors": anchors,
        "minOverlap": number(params.get("minOverlap", 0.62), 0, 1, "minOverlap"),
        "minDayNightDelta": number(params.get("minDayNightDelta", 15), 0, 255, "minDayNightDelta"),
        "maxLumaDelta": number(params.get("maxLumaDelta", 32), 0, 255, "maxLumaDelta"),
        "maxDrift": number(params.get("maxDrift", 0.025), 0, 0.25, "maxDrift"),
    }


def edge_scores(candidates, template):
    """Normalized correlation on bounded Sobel windows with explicit variance checks."""
    kernel = template.astype(np.float64)
    kernel -= kernel.mean()
    pixels = candidates.astype(np.float64)
    h, w = kernel.shape

    def totals(values):
        sums = np.pad(values.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
        return (sums[h:, w:] - sums[:-h, w:]) - (sums[h:, :-w] - sums[:-h, :-w])

    # A uniform patch has no meaningful correlation, including as a runner-up.
    variance_sum = totals(pixels * pixels) - totals(pixels) ** 2 / kernel.size
    denominator = np.sqrt(np.maximum(0, variance_sum) * np.sum(kernel * kernel))
    windows = np.lib.stride_tricks.sliding_window_view(pixels, kernel.shape)
    dot = np.einsum("ijkl,kl->ij", windows, kernel)
    scores = np.full_like(dot, -1.0)
    np.divide(dot, denominator, out=scores, where=(variance_sum > 1e-6) & (denominator > 1e-6))
    return scores.clip(-1, 1)


def patches(source, target, anchors, limit):
    """Match contrast-insensitive edge templates. Ambiguous peaks require review."""

    def gradient(img):
        x = cv2.Sobel(img, cv2.CV_32F, 1, 0)
        y = cv2.Sobel(img, cv2.CV_32F, 0, 1)
        return cv2.magnitude(x, y)

    if not anchors:
        return []
    a, b = gradient(source), gradient(target)
    H, W = a.shape
    records = []
    for name, (u, v) in anchors.items():
        x, y = round(u * (W - 1)), round(v * (H - 1))
        left, r = max(0, x - 10), min(W, x + 11)
        t, d = max(0, y - 10), min(H, y + 11)
        template = a[t:d, left:r]
        sx, sy = max(0, left - 32), max(0, t - 32)
        candidates = b[sy : d + 32, sx : r + 32]
        scores = edge_scores(candidates, template)
        _, best, _, (mx, my) = cv2.minMaxLoc(scores)
        scores[max(my - 2, 0) : my + 3, max(mx - 2, 0) : mx + 3] = -1
        reliable = float(template.std()) > 4 and best >= 0.56 and best - scores.max() > 0.035
        dx = (sx + mx - left) / W
        dy = (sy + my - t) / H
        drift = math.hypot(dx, dy)
        records.append(
            {
                "id": name,
                "confidence": round(best, 4) if reliable else None,
                "delta": [round(dx, 5), round(dy, 5)] if reliable else None,
                "drift": round(drift, 5) if reliable else None,
                "state": ("drift" if drift > limit else "stable") if reliable else "uncertain",
            }
        )
    return records


def compare_pair(gray, prev, views, times, j, i, limit, overlap):
    issues = []
    if overlap is None or overlap < limit["minOverlap"]:
        issues.append("CHECK_ALIGNMENT")
    diff = float(gray.mean() - prev.mean())
    change = None
    if {times[i], times[j]} == {"day", "night"}:
        change = diff if times[i] == "day" else -diff
        if change < limit["minDayNightDelta"]:
            issues.append("CHECK_DAY_NIGHT")
    elif times[i] == times[j] and abs(diff) > limit["maxLumaDelta"]:
        issues.append("EXPOSURE_DRIFT")
    matches = patches(prev, gray, limit["anchors"].get(views[i]), limit["maxDrift"])
    if any(m["state"] == "drift" for m in matches):
        issues.append("ANCHOR_DRIFT")
    if any(m["state"] == "uncertain" for m in matches):
        issues.append("ANCHOR_UNCERTAIN")
    return {
        "index": [j, i],
        "overlap": overlap,
        "lumaDelta": round(diff, 2),
        "dayMinusNight": round(change, 2) if change is not None else None,
        "anchors": matches,
        "issues": issues,
    }


def reproject(meta, xyz):
    camera = meta["camera"]
    rotation = frame(camera["yaw"], camera["elevation"])
    p = rotation @ (np.array(xyz) - camera["target"])
    return np.array([0.5, 0.5]) + camera["pixelsPerUnit"] * p[:2] / [meta["width"], -meta["height"]]


def check_continuity(outputs, metadata):
    """Join worker-resolved camera records with pixel checks, never with client claims."""
    report = outputs[0]["meta"]
    ensure(
        report["operation"] == "inspect" and len(metadata) == len(report["checks"]),
        "质检拼版与输入记录数量不符",
    )
    baseline = None
    records = []
    for i, current in enumerate(metadata):
        if (
            not current
            or current.get("engine") != "workloom.studio/1"
            or current.get("operation") != "scene"
        ):
            records.append({"index": i, "state": "unavailable"})
            continue
        if baseline is None:
            baseline = current
        diff = {}
        issues = []
        # Reproject the original anchors under the new camera, independent of image order.
        for name in sorted(baseline["anchors"].keys() | current["anchors"].keys()):
            if (
                name not in current["anchors"]
                or name not in baseline["anchors"]
                or name not in current["projection"]
            ):
                diff[name] = {"issue": "MISSING_ANCHOR"}
                issues.append("MISSING_ANCHOR")
                continue
            expected = baseline["anchors"][name]
            motion = math.dist(expected, current["anchors"][name])
            error = math.dist(reproject(current, expected), current["projection"][name])
            if motion > 1e-4:
                issues.append("WORLD_DRIFT")
            if error > 1e-4:
                issues.append("PROJECTION_DRIFT")
            diff[name] = {"world": round(motion, 6), "screen": round(error, 6)}
        same = current["geometryHash"] == baseline["geometryHash"]
        if current.get("structureHash", current["geometryHash"]) != baseline.get(
            "structureHash", baseline["geometryHash"]
        ):
            issues.append("GEOMETRY_CHANGED")
        records.append(
            {
                "index": i,
                "state": "review" if issues else "stable",
                "sameGeometryAndPaint": same,
                "anchors": diff,
                "issues": sorted(set(issues)),
            }
        )
        if issues:
            row = report["checks"][i]
            row["issues"] = sorted(set(row["issues"] + issues))
    available = {r["view"] for r in report["checks"] if not r["issues"]}
    report["gaps"] = sorted(set(report.get("requiredViews", [])) - available)
    report["worldChecks"] = records
    report["worldStatus"] = (
        "unavailable"
        if baseline is None
        else "review"
        if any(r["state"] != "stable" for r in records)
        else "single"
        if len(records) == 1
        else "stable"
    )
    return outputs
