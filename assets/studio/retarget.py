"""Turn sparse 2D motion into an independently rendered upper-body performance."""

import io
import json
import math
import re

import cv2
import numpy as np
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from .common import choice, ensure, fields, number, png
from .models import EXPRESSIONS, character
from .render import camera

KEY = "WorkLoom.Motion.1"
JOINTS = ("leftShoulder", "leftElbow", "leftWrist", "rightShoulder", "rightElbow", "rightWrist")


def snap(gray, points, radius):
    """Move approximate keypoints to nearby distinctive corners, preferring near ties."""
    strength = cv2.cornerMinEigenVal(gray, 3)
    H, W = gray.shape
    for i, (x, y) in enumerate(points):
        xx, yy = round(float(x)), round(float(y))
        xmin, ymin = max(0, xx - radius), max(0, yy - radius)
        xmax, ymax = min(W, xx + radius + 1), min(H, yy + radius + 1)
        strength_view = strength[ymin:ymax, xmin:xmax]
        a, b = np.ogrid[ymin:ymax, xmin:xmax]
        distance = np.hypot(b - x, a - y)
        weighted = strength_view * (1 - np.clip(distance / (radius + 1), 0, 1))
        if weighted.max() > 1e-4:
            v, u = np.unravel_index(weighted.argmax(), weighted.shape)
            points[i] = [u + xmin, v + ymin]


def motion(params, images):
    fields(params, "markers", "fps", "maxError", "snapRadius")
    fps = number(params.get("fps", 24), 1, 240, "fps")
    limit = number(params.get("maxError", 1.5), 0.2, 5, "maxError")
    markers = params.get("markers")
    ensure(type(markers) is list and 1 <= len(markers) <= 32, "需要 1 到 32 个标记点")
    w, h = images[0].size
    ensure(
        min(w, h) >= 32 and all(img.size == (w, h) for img in images),
        "动作帧必须等尺寸且至少 32 像素",
    )
    for pt in markers:
        ensure(type(pt) is list and len(pt) == 2, "标记点坐标错误")
        for a in pt:
            number(a, 0, 1, "坐标")
    scale = np.array([w - 1, h - 1], np.float32)
    points = np.asarray(markers, np.float32) * scale
    old = np.asarray(images[0].convert("L"))
    radius = number(params.get("snapRadius", 0), 0, 20, "snapRadius", True)
    if radius:
        snap(old, points, radius)
        markers = [[round(float(v), 6) for v in point / scale] for point in points]
    valid = np.ones(len(points), dtype=bool)
    frames = [{"index": 0, "seconds": 0, "points": markers}]
    view = images[-1].convert("RGB")
    draw = ImageDraw.Draw(view)
    colors = ["#ff7656", "#3edbd0", "#fcdd78", "#6886ff"]
    for i, image in enumerate(images[1:], 1):
        new = np.asarray(image.convert("L"))
        moved, status, error = cv2.calcOpticalFlowPyrLK(
            old, new, points, None, winSize=(21, 21), maxLevel=3
        )
        back, reverse, _ = cv2.calcOpticalFlowPyrLK(
            new, old, moved, None, winSize=(21, 21), maxLevel=3
        )
        valid &= (status[:, 0] > 0) & (reverse[:, 0] > 0) & (error[:, 0] < 35)
        valid &= (np.linalg.norm(back - points, axis=1) <= limit) & np.all(
            (moved >= 0) & (moved <= scale), axis=1
        )
        row = []
        for j, ok in enumerate(valid):
            if ok:
                draw.line([tuple(points[j]), tuple(moved[j])], fill=colors[j % 4], width=3)
                row.append([round(float(v), 6) for v in moved[j] / scale])
            else:
                row.append(None)
        frames.append({"index": i, "seconds": round(i / fps, 6), "points": row})
        points = np.where(valid[:, None], moved, points)
        old = new
    ensure(
        any(point is not None for point in frames[1]["points"]),
        "初始点已丢失，请选择纹理角点并缩短采样间隔",
    )
    for j, (x, y) in enumerate(points):
        if valid[j]:
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=colors[j % 4], outline="white")
    track = PngInfo()
    track.add_text(KEY, json.dumps([r["points"] for r in frames], separators=(",", ":")))
    return [
        png(
            view,
            "motion",
            pnginfo=track,
            frames=frames,
            fps=fps,
            lost=[j for j, v in enumerate(valid) if not v],
            space="normalized-2d",
        )
    ]


def load_track(data):
    # The original bitmap was already checked by decode. Trust no embedded payload.
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as track:
            payload = track.text.get(KEY, "")
            ensure(
                type(payload) is str and 0 < len(payload) <= 65536, "请选择含有动捕记录的原始轨迹图"
            )
            rows = json.loads(payload)
    except (OSError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("动捕记录无法读取") from exc
    ensure(type(rows) is list and 2 <= len(rows) <= 48, "轨迹必须有 2 到 48 帧")
    for row in rows:
        ensure(
            type(row) is list and 6 <= len(row) <= 32 and len(row) == len(rows[0]),
            "动捕轨迹关节数不一致",
        )
        for point in row:
            if point is not None:
                ensure(type(point) is list and len(point) == 2, "轨迹坐标格式错误")
                for value in point:
                    number(value, 0, 1, "轨迹坐标")
    return rows


def angles(points):
    """Preserve relative joint angles after cancelling the shoulder line's roll."""
    left = points[0] - points[3]
    span = np.linalg.norm(left)
    ensure(span >= 6, "两肩过于接近，请改用正面机位")
    axis = left / span
    ensure(axis[0] > 0.5, "请检查左右肩次序，重放需要正面机位")
    down = np.array([-axis[1], axis[0]])
    values = []
    clamped = []
    for start, side in ((0, 1), (3, -1)):
        for joint, limit in ((start, 117), (start + 1, 157)):
            segment = points[joint + 1] - points[joint]
            ensure(np.linalg.norm(segment) >= 3, "肩、肘或腕重合，请重新绑定对应标记点")
            outward = float(segment @ axis) * side
            theta = math.degrees(math.atan2(outward, float(segment @ down)))
            # A raised inward wrist projects slightly past 180 degrees.
            if theta < -120:
                theta += 360
            if theta < 0 or theta > limit:
                clamped.append(JOINTS[joint + 1])
            values.append(round(float(np.clip(theta, 0, limit)), 3))
    return values, clamped


def replay(params, images, inputs):

    fields(
        params,
        "markers",
        "rig",
        "fps",
        "maxError",
        "snapRadius",
        "seed",
        "outfit",
        "expression",
        "width",
        "height",
        "transparent",
        "yaw",
        "startFrame",
        "frames",
        "smooth",
    )
    rate = number(params.get("fps", 24), 1, 240, "fps")
    if len(images) == 1:
        rows = load_track(inputs[0])
    else:
        trace = motion(
            {k: params[k] for k in ("markers", "fps", "maxError", "snapRadius") if k in params},
            images,
        )
        rows = [row["points"] for row in trace[0]["meta"]["frames"]]
    mapping = params.get("rig", [0, 1, 2, 3, 4, 5])
    ensure(
        type(mapping) is list
        and len(mapping) == 6
        and all(type(v) is int and 0 <= v < len(rows[0]) for v in mapping)
        and len(set(mapping)) == 6,
        "请按角色自身左右顺序绑定左右肩、肘、腕共六个不同标记点",
    )
    start = number(params.get("startFrame", 0), 0, len(rows) - 2, "startFrame", True)
    count = number(
        params.get("frames", len(rows) - start), 2, min(24, len(rows) - start), "frames", True
    )
    scale = np.array(images[0].size) - 1
    points = []
    for index, row in enumerate(rows[start : start + count], start):
        ensure(
            all(row[j] is not None for j in mapping),
            f"第 {index + 1} 帧的关节丢失，请缩短片段或重新标定",
        )
        points.append(np.array([row[j] for j in mapping]) * scale)
    seed = number(params.get("seed", 7), 0, 2**31 - 1, "seed", True)
    outfit = params.get("outfit", "#2667aa")
    ensure(type(outfit) is str and re.fullmatch("#[a-fA-F0-9]{6}", outfit), "颜色格式应为 #RRGGBB")
    expression = choice(params.get("expression", "smile"), EXPRESSIONS)
    yaw = number(params.get("yaw", 0), -180, 180, "yaw")
    smooth = number(params.get("smooth", 0.35), 0, 1, "smooth")
    size, center, span, elev, alpha = camera("character", params, count)
    output = []
    for index, point in enumerate(points):
        if 0 < index < count - 1:
            point = point * (1 - smooth) + smooth * (points[index - 1] + points[index + 1]) / 2
        (left, lf, right, rf), limited = angles(point)
        obj = character(seed, outfit, expression, "stand", left, right, forearms=(lf, rf))
        image, _, meta = obj.render(yaw, elev, size, center, span, transparent=alpha)
        output.append(
            png(
                image,
                f"pose-{index:02d}",
                frame=index,
                sourceFrame=start + index,
                fps=rate,
                seconds=round(index / rate, 6),
                jointMap=dict(zip(JOINTS, mapping)),
                angles={"leftArm": left, "leftForearm": lf, "rightArm": right, "rightForearm": rf},
                limitedJoints=limited,
                seed=seed,
                outfit=outfit,
                expression=expression,
                **meta,
            )
        )
    return output
