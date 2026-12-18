"""Image derivatives, protected layers, contact sheets and sparse motion capture."""

import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .common import choice, decode, digest, ensure, fields, number, png, region
from .continuity import compare_pair, thresholds
from .retarget import motion, replay


def protections(params, size):
    values = params.get("protect", [])
    ensure(type(values) is list and len(values) <= 16, "最多 16 个保护区")
    return [region(box, size) for box in values]


def matches(a, b, lock, offset):
    # Compare bounded strips even if the entire high-resolution frame is locked.
    left, top, right, bottom = lock
    dx, dy = offset
    for y in range(top, bottom, 64):
        end = min(y + 64, bottom)
        if (
            a.crop((left, y, right, end)).tobytes()
            != b.crop((left - dx, y - dy, right - dx, end - dy)).tobytes()
        ):
            return False
    return True


def cutout(image, locks, tolerance):
    """Remove only contiguous matte pixels reachable from an edge."""
    pixels = np.asarray(image)
    if pixels[:, :, 3].min() < 255:
        return image.copy()
    rgb = pixels[:, :, :3]
    corners = np.array([rgb[0, 0], rgb[0, -1], rgb[-1, 0], rgb[-1, -1]])
    bg = np.median(corners, axis=0).astype(int)
    mask = cv2.inRange(
        rgb,
        tuple((bg - tolerance).clip(0).tolist()),
        tuple((bg + tolerance).clip(max=255).tolist()),
    )
    for x, y, r, b in locks:
        mask[y:b, x:r] = 0
    # Pad with foreground-valued matte so all exterior pixels form one component.
    padded = np.pad(mask, 1, constant_values=255)
    cv2.floodFill(padded, None, (0, 0), 127, flags=4)
    remove = padded[1:-1, 1:-1] == 127
    ensure(0 < remove.sum() < remove.size, "无法从边缘分离背景，请更换纯色背景或使用现成透明图")
    out = image.copy()
    out.putalpha(Image.fromarray(np.where(remove, 0, 255).astype(np.uint8)))
    return out


def derive(params, image):
    fields(params, "mode", "box", "protect", "tolerance", "lengthMm")
    mode = choice(
        params.get("mode", "crop"), ("crop", "detail", "annotate", "cutout", "white", "scale")
    )
    locks = protections(params, image.size)
    box = region(params.get("box", [0, 0, 1, 1]), image.size)
    x, y, right, bottom = box
    offset = (0, 0)
    meta = {"protectPixels": locks, "sourceSize": image.size, "boxPixels": box}
    if mode in ("crop", "detail"):
        ensure(
            all(x <= a and y <= b and right >= r and bottom >= t for a, b, r, t in locks),
            "保护区无法完整保留，请重选裁切范围或补采",
        )
        result = image.crop(box)
        offset = (x, y)
    elif mode in ("cutout", "white"):
        result = cutout(
            image, locks, number(params.get("tolerance", 23), 0, 128, "tolerance", True)
        )
        mask = result.getchannel("A")
        ensure(mask.getbbox(), "图像没有可见主体")
        if mode == "white":
            result = Image.alpha_composite(Image.new("RGBA", result.size, "white"), result)
    else:
        result = image.copy()
        draw = ImageDraw.Draw(result)
        w = max(1, min(image.size) // 180)
        if mode == "annotate":
            draw.rectangle((x, y, right - 1, bottom - 1), outline="#fa623d", width=w)
            draw.ellipse((x, y, x + 3 * w, y + 3 * w), fill="#fff8db")
        else:
            mm = number(params.get("lengthMm"), 0.01, 1e6, "lengthMm")
            ensure(right - x >= 75 and bottom - y >= 20, "比例尺所在选区过小")
            draw.rectangle((x, bottom - 20, right - 1, bottom - 1), fill="white")
            for i in range(10):
                if i % 2 == 0:
                    draw.rectangle(
                        (
                            x + (right - x) * i // 10,
                            bottom - 7,
                            x + (right - x) * (i + 1) // 10 - 1,
                            bottom - 1,
                        ),
                        fill="black",
                    )
            draw.text((x + 2, bottom - 20), f"{mm:g} mm", fill="black")
            meta.update(mmPerPixel=mm / (right - x), calibration="user-provided")
    for lock in locks:
        ensure(
            matches(image, result, lock, offset),
            "加工会改动保护区像素",
        )
    meta.update(translation=[-offset[0], -offset[1]], protectedPixelsChanged=0)
    output = [png(result, mode, **meta)]
    if mode in ("cutout", "white"):
        output.append(png(mask, "mask", mode=mode))
    return output


def composite(params, images):
    fields(params, "layers", "protect", "shadow")
    base = images[0]
    W, H = base.size
    locks = protections(params, base.size)
    layers = params.get("layers")
    ensure(type(layers) is list and len(layers) == len(images) - 1, "每张前景需要且仅需一个变换")
    ensure(
        W * H * (len(layers) * 2 + 3) <= 18_000_000, "分层合成总像素超限，请减少图层或下调底片尺寸"
    )
    shadow = number(params.get("shadow", 0), 0, 1, "shadow")
    frame = base.copy()
    refs = [(box, digest(base.crop(box).tobytes())) for box in locks]
    output = []
    transforms = []
    for i, (src, entry) in enumerate(zip(images[1:], layers), 1):
        fields(entry, "x", "y", "scale", "protect")
        x = round(number(entry.get("x", 0), 0, 1, "x") * W)
        y = round(number(entry.get("y", 0), 0, 1, "y") * H)
        w = round(number(entry.get("scale", src.width / W), 0.00001, 1, "scale") * W)
        h = round(w * src.height / src.width)
        ensure(w > 0 and h > 0 and x + w <= W and y + h <= H, "前景必须完整落入底片")
        fg = src.resize((w, h), Image.Resampling.LANCZOS)
        mask = fg.getchannel("A")
        ensure(mask.getbbox(), "前景为空")
        if shadow:
            shade = Image.new("L", frame.size)
            shade.paste(mask, (x + W // 120, y + H // 75))
            shade = shade.filter(ImageFilter.GaussianBlur(max(1, min(W, H) / 95)))
            layer = Image.new("RGBA", base.size, "#18263e")
            layer.putalpha(shade.point(lambda a: round(a * shadow)))
            frame.alpha_composite(layer)
            output.append(png(layer, f"shadow-{i}"))
        frame.alpha_composite(fg, (x, y))
        transformed = []
        for left, t, r, b in protections(entry, src.size):
            box = (
                math.floor(left * w / src.width),
                math.floor(t * h / src.height),
                math.ceil(r * w / src.width),
                math.ceil(b * h / src.height),
            )
            check = fg.crop(box)
            ensure(check.getchannel("A").getextrema() == (255, 255), "前景保护区必须完全不透明")
            target = (x + box[0], y + box[1], x + box[2], y + box[3])
            refs.append((target, digest(check.tobytes())))
            transformed.append(target)
        for lock, original in refs:
            ensure(original == digest(frame.crop(lock).tobytes()), f"图层 {i} 遮挡或更改了保护区")
        transform = {
            "index": i,
            "target": [x, y, w, h],
            "sourceSize": src.size,
            "protected": transformed,
        }
        transforms.append(transform)
        output.extend(
            [
                png(fg, f"layer-{i}", transform=transform),
                png(mask, f"mask-{i}", transform=transform),
            ]
        )
    diff = np.any(np.asarray(frame) != np.asarray(base), axis=2)
    ensure(diff.any(), "未检测到可见的合成变化")
    return [
        png(frame, "composite", layers=transforms, protectPixels=locks, protectedPixelsChanged=0),
        png(Image.fromarray(diff), "difference"),
        *output,
    ]


def names(values, expected=None):
    ensure(
        type(values) is list
        and len(values) <= 24
        and (expected is None or expected == len(values))
        and all(type(v) is str and 0 < len(v) <= 60 and v.strip() for v in values),
        "视角或时段标签数量与输入不符",
    )
    return values


def edge_overlap(a, b):
    left = cv2.Canny(a, 32, 90) > 0
    right = cv2.Canny(b, 32, 90) > 0
    if min(left.sum(), right.sum()) < 10:
        return None
    kernel = np.ones((3, 3), np.uint8)

    def overlap(src, dst):
        return cv2.dilate(dst.astype(np.uint8), kernel)[src].mean()

    return round(float(min(overlap(left, right), overlap(right, left))), 4)


def inspect(params, images):
    fields(
        params,
        "views",
        "requiredViews",
        "times",
        "minWidth",
        "minHeight",
        "minOverlap",
        "minDayNightDelta",
        "maxDrift",
        "maxLumaDelta",
        "anchors",
    )
    n = len(images)
    views = names(params.get("views", [f"input-{i + 1}" for i in range(n)]), n)
    required = names(params.get("requiredViews", []))
    times = names(params.get("times", ["unknown"] * n), n)
    minwidth = number(params.get("minWidth", 1), 1, 8192, "minWidth", True)
    minheight = number(params.get("minHeight", 1), 1, 8192, "minHeight", True)
    limit = thresholds(params)
    ensure(limit["anchors"].keys() <= set(views), "锚点引用了未知机位")
    cols = math.ceil(math.sqrt(n))
    sheet = Image.new("RGB", (cols * 256, math.ceil(n / cols) * 220), "#152a3b")
    findings = []
    matrices = []
    hashes = {}
    represented = set()
    pairs = []
    for i, image in enumerate(images):
        x, y = i % cols * 256, i // cols * 220
        factor = min(242 / image.width, 186 / image.height)
        small = image.resize(
            (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
        )
        sheet.paste(small, (x + 128 - small.width // 2, y + 97 - small.height // 2), small)
        gray = np.asarray(image.convert("L").resize((160, 160)))
        issues = []
        signature = digest(image.width.to_bytes(4, "big") + image.tobytes())
        if image.width < minwidth or image.height < minheight:
            issues.append("RESOLUTION")
        if not image.getbbox() or gray.std() < 3:
            issues.append("EMPTY_OR_FLAT")
        if signature in hashes:
            issues.append("DUPLICATE")
        else:
            hashes[signature] = i
        for j, prev in enumerate(matrices):
            delta = float(cv2.absdiff(gray, prev).mean())
            if delta < 2.5 and "DUPLICATE" not in issues:
                issues.append("NEAR_DUPLICATE")
            if views[j] == views[i]:
                overlap = edge_overlap(gray, prev)
                pair = compare_pair(gray, prev, views, times, j, i, limit, overlap)
                pairs.append(pair)
                issues.extend(pair["issues"])
        matrices.append(gray)
        if not issues:
            represented.add(views[i])
        findings.append(
            {
                "index": i,
                "view": views[i],
                "time": times[i],
                "issues": sorted(set(issues)),
                "samePixelsAs": hashes[signature] if "DUPLICATE" in issues else None,
                "meanLuma": round(float(gray.mean()), 2),
                "edgeVariance": round(float(cv2.Laplacian(gray, cv2.CV_32F).var()), 2),
            }
        )
        ImageDraw.Draw(sheet).text(
            (x + 9, y + 197),
            f"{i + 1:02d}  {'CHECK' if issues else 'REVIEW'}",
            fill="#ffad7c" if issues else "white",
        )
    return [
        png(
            sheet,
            "contact-sheet",
            checks=findings,
            thresholds=limit,
            pairs=pairs,
            requiredViews=required,
            gaps=sorted(set(required) - represented),
            reviewRequired=True,
        )
    ]


def process(op, params, inputs):
    if op == "derive" and params.get("mode", "crop") in ("crop", "detail"):
        return derive(params, decode(inputs[0], 24_000_000, crop_only=True))
    remaining = 20_000_000
    images = []
    for data in inputs:
        image = decode(data, min(remaining, 8_000_000))
        remaining -= image.width * image.height
        images.append(image)
    try:
        if op == "derive":
            return derive(params, images[0])
        if op == "composite":
            return composite(params, images)
        if op == "motion":
            return motion(params, images)
        if op == "retarget":
            return replay(params, images, inputs)
        return inspect(params, images)
    except cv2.error as exc:
        raise ValueError("无法处理该组图像，请检查图像内容与尺寸") from exc
