"""Process untrusted studio inputs as bounded binary objects, never as paths."""

import io
import math
import struct
from hashlib import sha256

from PIL import Image, ImageOps


def ensure(test, message):
    if not test:
        raise ValueError(message)


def fields(mapping, *allowed):
    ensure(isinstance(mapping, dict) and mapping.keys() <= set(allowed), "工序参数含有未知字段")


def number(value, low, high, name="参数", integer=False):
    ensure(
        type(value) in ((int,) if integer else (int, float))
        and low <= value <= high
        and math.isfinite(value),
        f"{name} 必须在 {low}–{high} 之间",
    )
    return value


def choice(value, options):
    ensure(type(value) is str and value in options, "参数可选值为 " + ", ".join(options))
    return value


def choices(values, options):
    ensure(type(values) is list and 0 < len(values) <= len(options), "需要有效的非空选项列表")
    for val in values:
        choice(val, options)
    ensure(len(set(values)) == len(values), "列表内选项不能重复")
    return values


def digest(data):
    return sha256(data).hexdigest()


def decode(data, max_pixels=8_000_000, *, crop_only=False):
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
            ensure(
                image.width * image.height <= max_pixels
                and max(image.size) <= (16384 if crop_only else 8192)
                and not getattr(image, "is_animated", False),
                "图片尺寸超限或不是单帧图片",
            )
            # A single large original may be cropped without promoting every pixel to RGBA.
            ImageOps.exif_transpose(image, in_place=True)
            out = (
                image
                if crop_only
                and image.mode in ("L", "RGB", "RGBA")
                and "transparency" not in image.info
                else image.convert("RGBA")
            )
            out.info.clear()
            return out
    except (OSError, SyntaxError, struct.error, OverflowError, Image.DecompressionBombError) as exc:
        raise ValueError("原件损坏或图片格式不支持") from exc


def artifact(data, mime, role, **meta):
    return {"data": data, "mime": mime, "role": role, "meta": meta}


class LimitedPNG(io.BytesIO):
    def write(self, data):
        ensure(
            self.tell() + len(data) <= 32 * 1024**2, "无损 PNG 超过 32 MiB，请缩小选区，未进行缩放"
        )
        return super().write(data)


def png(image, role, pnginfo=None, **meta):
    out = LimitedPNG()
    image.save(out, format="PNG", compress_level=4, pnginfo=pnginfo)
    return artifact(
        out.getvalue(), "image/png", role, width=image.width, height=image.height, **meta
    )


def region(box, size):
    ensure(type(box) is list and len(box) == 4, "选区需要归一化的 [左, 上, 宽, 高]")
    x, y, w, h = (number(val, 0, 1, "坐标") for val in box)
    ensure(x < x + w <= 1 and y < y + h <= 1, "选区越界或为空")
    W, H = size
    return (math.floor(x * W), math.floor(y * H), math.ceil((x + w) * W), math.ceil((y + h) * H))
