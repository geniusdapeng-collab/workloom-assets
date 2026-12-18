"""Decode, orient, measure and OCR source bytes entirely on the local machine."""

import csv
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .documents import DOCUMENTS, Evidence, document

MIMES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
MAX_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 24_000_000
VERSION = "color-edge-grid/v1"


def decode(data: bytes, mime: str | None = None) -> Image.Image:
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("invalid image size")
    try:
        with Image.open(io.BytesIO(data), formats=list(MIMES.values())) as image:
            if (mime is not None and image.format != MIMES.get(mime)) or getattr(
                image, "is_animated", False
            ):
                raise ValueError("format mismatch or animated input")
            if image.width * image.height > MAX_PIXELS or max(image.size) > 16384:
                raise ValueError("image dimensions exceed limit")
            image.load()
            upright = ImageOps.exif_transpose(image)
            if "A" in upright.getbands() or "transparency" in upright.info:
                rgba = upright.convert("RGBA")
                result = Image.new("RGB", upright.size, "white")
                result.paste(rgba, mask=rgba.getchannel("A"))
                return result
            return upright.convert("RGB")
    except (
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
        EOFError,
        IndexError,
        TypeError,
    ) as exc:
        raise ValueError("invalid image") from exc


def _unit(vector):
    return vector / max(1e-8, float(np.linalg.norm(vector)))


def visual(image: Image.Image) -> dict:
    """Independent color, structure and light cues. dHash is for grouping only."""
    patch = np.asarray(image.resize((96, 96), Image.Resampling.BOX))
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 3, 3], [0, 180, 0, 256, 0, 256]).ravel()
    # Treat neutral pixels with arbitrary near-zero saturation as one hue.
    hist.reshape(12, 3, 3)[0, 0] = hist.reshape(12, 3, 3)[:, 0].sum(axis=0)
    hist.reshape(12, 3, 3)[1:, 0] = 0
    grid = cv2.resize(patch, (4, 4), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    xy = [cv2.Sobel(gray, cv2.CV_32F, i, 1 - i) for i in (1, 0)]
    magnitude, angle = cv2.cartToPolar(*xy)
    regions = np.repeat(np.repeat(np.arange(16).reshape(4, 4), 24, 0), 24, 1)
    bins = regions * 8 + (angle * (8 / math.pi)).astype(np.int32) % 8
    edges = np.bincount(bins.ravel(), weights=magnitude.ravel(), minlength=128)
    vector = _unit(
        np.concatenate(
            [_unit(np.sqrt(hist)), 0.8 * _unit(grid.ravel() + 0.02), 0.8 * _unit(np.sqrt(edges))]
        )
    )
    thumb = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    dhash = np.packbits(thumb[:, 1:] > thumb[:, :-1]).tobytes().hex()
    return {
        "version": VERSION,
        "hash": dhash,
        "vector": np.round(vector, 6).tolist(),
        "dimensions": len(vector),
        "meanRGB": patch.mean((0, 1)).round().astype(int).tolist(),
        "luma": round(float(gray.mean()), 2),
        "sharpness": round(float(cv2.Laplacian(gray, cv2.CV_32F).var()), 2),
    }


def _environment():
    # Deliberately keep credentials, database URLs and proxy settings out of subprocesses.
    return {
        k: os.environ[k]
        for k in ("PATH", "HOME", "TMPDIR", "LANG", "TESSDATA_PREFIX")
        if k in os.environ
    }


def _tesseract(tsv, width, height):
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if not row["text"] or row["level"] != "5":
            continue
        yield {
            "text": row["text"],
            "confidence": float(row["conf"]) / 100,
            "regionNormalized": [
                int(row[key]) / size
                for key, size in zip(
                    ("left", "top", "width", "height"), (width, height, width, height), strict=True
                )
            ],
        }


def _clamp(box):
    x, y, w, h = box
    a, b = max(0, x), max(0, y)
    c, d = min(1, x + w), min(1, y + h)
    if c <= a or d <= b:
        raise ValueError("empty OCR box")
    return [a, b, c - a, d - b]


def _ocr(image, evidence):
    choice = os.getenv("ASSETS_OCR", "auto")
    if choice == "off":
        return ["ocr-disabled"]
    if choice == "auto":
        choice = "vision" if sys.platform == "darwin" and shutil.which("swift") else "tesseract"
    if choice == "vision":
        command = ["swift", str(Path(__file__).with_name("vision.swift"))]
    elif choice == "tesseract":
        command = ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "11", "tsv"]
    else:
        raise ValueError("unknown OCR backend")
    if not shutil.which(command[0]):
        return ["ocr-unavailable"]
    image.thumbnail((2048, 2048))
    png = io.BytesIO()
    image.save(png, format="PNG")
    try:
        result = subprocess.run(
            command,
            input=png.getvalue(),
            capture_output=True,
            timeout=35,
            check=True,
            env=_environment(),
        )
        rows = (
            json.loads(result.stdout)
            if choice == "vision"
            else _tesseract(result.stdout.decode(), *image.size)
        )
        warnings = []
        for index, row in enumerate(rows, 1):
            score = float(row["confidence"])
            if not 0 <= score <= 1:
                raise ValueError("invalid OCR confidence")
            if score < 0.8:
                warnings.append(f"ocr:{index}:low-confidence")
            evidence.add(
                f"ocr:{index}",
                row["text"],
                confidence=score,
                regionNormalized=_clamp(row["regionNormalized"]),
                engine=choice,
            )
        if not evidence.items:
            warnings.append("no-readable-text")
        return warnings
    except subprocess.TimeoutExpired:
        return ["ocr-timeout"]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, csv.Error, KeyError):
        return ["ocr-failed"]


def _video_info(path):
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration",
            "-of",
            "json",
            "-i",
            str(path),
        ],
        capture_output=True,
        timeout=6,
        check=True,
        env=_environment(),
    )
    stream = json.loads(probe.stdout)["streams"][0]
    width, height = int(stream["width"]), int(stream["height"])
    duration = float(stream["duration"])
    if not (
        1 <= width <= 8192
        and 1 <= height <= 8192
        and width * height <= MAX_PIXELS
        and 0 < duration <= 3600
    ):
        raise ValueError("video outside bounds")
    return {"width": width, "height": height, "durationMs": round(duration * 1000)}


def _video(data, count):
    if not 12 <= len(data) <= MAX_BYTES or data[4:8] != b"ftyp":
        raise ValueError("expected MP4")
    with tempfile.TemporaryDirectory(prefix="assets-frames-") as root:
        path = Path(root) / "source.mp4"
        try:
            path.write_bytes(data)
            info = _video_info(path)
            frames = []
            for i in range(count):
                # Stable time samples, not a claim of scene boundaries or independent views.
                location = info["durationMs"] * i // count
                command = [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-threads",
                    "1",
                    "-max_alloc",
                    "120000000",
                    "-protocol_whitelist",
                    "file",
                    "-f",
                    "mov",
                    "-ss",
                    f"{location / 1000:.3f}",
                    "-i",
                    str(path),
                    "-map",
                    "0:v:0",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "mjpeg",
                    "-q:v",
                    "2",
                    "-f",
                    "image2pipe",
                    "pipe:1",
                ]
                frame = subprocess.run(
                    command, capture_output=True, timeout=8, check=True, env=_environment()
                )
                decode(frame.stdout, "image/jpeg")
                frames.append(
                    {
                        "timeMs": location,
                        "mime": "image/jpeg",
                        "role": f"frame-{i + 1}",
                        "data": frame.stdout,
                    }
                )
            return info, frames
        except (OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError) as exc:
            raise ValueError("cannot read MP4, check ffprobe and ffmpeg") from exc


def keyframes(data: bytes, count: int = 3) -> list[dict]:
    if type(count) is not int or not 1 <= count <= 8:
        raise ValueError("request between one and eight frames")
    return _video(data, count)[1]


def extract(data: bytes, mime: str, *, ocr: bool = True) -> dict:
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("file size outside bounds")
    if mime in DOCUMENTS:
        return document(data, mime)
    evidence = Evidence()
    if mime in MIMES:
        image = decode(data, mime)
        features = visual(image)
        width, height = image.size
        return {
            **evidence.summary(_ocr(image, evidence) if ocr else ["ocr-skipped"]),
            "features": features,
            "width": width,
            "height": height,
        }
    if mime == "video/mp4":
        info, frames = _video(data, 1)
        return {**evidence.summary([]), **info, "features": visual(decode(frames[0]["data"]))}
    if mime in ("audio/wav", "audio/x-wav"):
        try:
            with wave.open(io.BytesIO(data)) as source:
                rate = source.getframerate()
                channels = source.getnchannels()
                frames = source.getnframes()
                if not (
                    1 <= channels <= 8
                    and 1000 <= rate <= 384000
                    and frames > 0
                    and len(source.readframes(frames)) == frames * channels * source.getsampwidth()
                ):
                    raise ValueError("invalid PCM audio")
                return {
                    **evidence.summary([]),
                    "durationMs": round(1000 * frames / rate),
                    "sampleRate": rate,
                    "channels": channels,
                }
        except (wave.Error, EOFError, OSError) as exc:
            raise ValueError("invalid WAV") from exc
    raise ValueError("unsupported format")
