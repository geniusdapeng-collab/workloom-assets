"""Deterministic rendering of locked geometry and independent camera positions."""

import re
from itertools import product

from .common import artifact, choice, choices, ensure, fields, number, png
from .geometry import Mesh
from .models import EXPRESSIONS, MODELS, POSES, THEMES, VIEWS, character, kettle, station


def layout(params, seed, theme, season):
    """A custom plan replaces the template with bounded user geometry."""
    if "layout" not in params:
        return station(seed, theme, season)
    parts = params["layout"]
    ensure(type(parts) is list and 1 <= len(parts) <= 96, "自定义布局需要 1–96 个部件")
    mesh = Mesh()
    for part in parts:
        fields(part, "id", "center", "size", "shape", "color")
        anchor = part.get("id")
        ensure(
            type(anchor) is str
            and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", anchor)
            and anchor not in mesh.anchors,
            "部件编号无效或重复",
        )
        paint = part.get("color", "#288899")
        ensure(
            type(paint) is str and re.fullmatch("#[a-fA-F0-9]{6}", paint), "颜色格式应为 #RRGGBB"
        )
        shape = choice(part.get("shape", "box"), ("box", "sphere", "cylinder"))
        center, size = part.get("center"), part.get("size")
        ensure(
            type(size) is list and type(center) is list and len(size) == len(center) == 3,
            "部件中心与尺寸各需要三个数值",
        )
        for c, d, low, high in zip(center, size, (-4, -0.9, -3), (4, 2.7, 3)):
            number(c, low, high, "部件中心")
            number(d, 0.015, high - low, "部件尺寸")
            ensure(low <= c - d / 2 and c + d / 2 <= high, "部件须在设计框内")
        if shape == "box":
            mesh.box(center, size, paint)
        elif shape == "sphere":
            mesh.sphere(center, [v / 2 for v in size], paint, n=8)
        else:
            x, y, z = center
            d, h, d2 = size
            ensure(d == d2, "圆柱体的两个直径须相等")
            mesh.tube((x, y - h / 2, z), (x, y + h / 2, z), d / 2, paint, n=12)
        mesh.mark(anchor, center)
    return mesh.build()


def camera(model, params, count):
    width, height, center, span, elevation = {
        "station": (960, 640, (0, 0.57, 0), (11.1, 8.36), 26),
        "character": (640, 800, (0, 1.10, 0), (2.02, 2.56), 5),
        "kettle": (720, 720, (0.073, 0.542, 0), (2.38, 1.87), 18),
    }[model]
    w = number(params.get("width", width), 128, 1536, "width", True)
    h = number(params.get("height", height), 128, 1536, "height", True)
    ensure(count <= 24 and count * w * h <= 18_000_000, "单批最多 24 张，共 1800 万像素")
    transparent = params.get("transparent", False)
    ensure(type(transparent) is bool, "transparent 应为布尔值")
    return ((w, h), center, span, elevation, transparent)


def render(op, params):
    seed = number(params.get("seed", 7), 0, 2**31 - 1, "seed", True)
    outfit = params.get("outfit", "#2667aa")
    ensure(
        isinstance(outfit, str) and re.fullmatch("#[a-fA-F0-9]{6}", outfit), "颜色格式应为 #RRGGBB"
    )
    theme = choice(params.get("theme", "sci-fi"), THEMES)
    season = choice(params.get("season", "summer"), ("spring", "summer", "autumn", "winter"))
    base = ["seed", "width", "height", "transparent"]
    scene = ["theme", "season", "layout"]
    if op == "scene":
        fields(params, *base, *scene, "times", "views", "depth")
        angles = choices(
            params.get("views", ["three-quarter", "reverse"]),
            ("front", "three-quarter", "side", "reverse", "left"),
        )
        times = choices(params.get("times", ["day"]), ("day", "night"))
        size, center, span, elev, alpha = camera("station", params, len(angles) * len(times))
        with_depth = params.get("depth", False)
        ensure(type(with_depth) is bool, "depth 应为布尔值")
        obj = layout(params, seed, theme, season)
        out = []
        for view, time in product(angles, times):
            img, z_image, meta = obj.render(
                VIEWS[view], elev, size, center, span, time == "night", alpha, with_depth
            )
            out.append(
                png(img, view, view=view, time=time, theme=theme, season=season, seed=seed, **meta)
            )
            if z_image is not None:
                out.append(
                    png(z_image, "depth", view=view, time=time, depthScale="near-255-far-1", **meta)
                )
        return out
    if op in ("pose", "character"):
        if op == "character":
            fields(params, *base, "outfit", "views", "expressions", "poses")
            angles = choices(
                params.get("views", ["front", "three-quarter", "side", "back"]),
                ("front", "three-quarter", "side", "back", "left"),
            )
            expressions = choices(params.get("expressions", ["smile"]), EXPRESSIONS)
            poses = choices(params.get("poses", ["stand"]), POSES)
            override = {}
        else:
            fields(params, *base, "outfit", "leftArm", "rightArm", "mouth", "expression", "yaw")
            angles = ["interactive"]
            expressions = [choice(params.get("expression", "smile"), EXPRESSIONS)]
            poses = ["stand"]
            override = {
                "left": number(params.get("leftArm", 30), 0, 165, "leftArm"),
                "right": number(params.get("rightArm", 10), 0, 165, "rightArm"),
                "mouth": number(params.get("mouth", 0), 0, 1, "mouth"),
            }
        size, center, span, elev, alpha = camera(
            "character", params, len(angles) * len(expressions) * len(poses)
        )
        out = []
        for expr, pose in product(expressions, poses):
            obj = character(seed, outfit, expr, pose, **override)
            for view in angles:
                yaw = (
                    VIEWS[view] if view in VIEWS else number(params.get("yaw", 0), -180, 180, "yaw")
                )
                img, _, meta = obj.render(yaw, elev, size, center, span, transparent=alpha)
                out.append(
                    png(
                        img,
                        view,
                        view=view,
                        expression=expr,
                        pose=pose,
                        controls=override,
                        seed=seed,
                        outfit=outfit,
                        **meta,
                    )
                )
        return out
    model = choice(params.get("model", "kettle"), MODELS)
    ensure(model == "station" or "layout" not in params, "自定义空间需选择 station")
    if op == "model3d":
        fields(params, "seed", "model", "outfit", *scene)
    else:
        fields(params, *base, "frames", "model", "outfit", *scene)
    obj = {
        "station": lambda: layout(params, seed, theme, season),
        "character": lambda: character(seed, outfit, "smile", "stand"),
        "kettle": lambda: kettle(outfit),
    }[model]()
    if op == "model3d":
        return [
            artifact(
                obj.glb(),
                "model/gltf-binary",
                "model",
                geometryHash=obj.hash,
                triangles=len(obj.xyz),
                anchors=obj.anchors,
                model=model,
            )
        ]
    frames = number(params.get("frames", 12), 4, 24, "frames", True)
    size, center, span, elev, alpha = camera(model, params, frames)
    out = []
    for i in range(frames):
        img, _, meta = obj.render(360 * i / frames, elev, size, center, span, transparent=alpha)
        out.append(png(img, f"frame-{i:02d}", frame=i, frames=frames, model=model, **meta))
    return out
