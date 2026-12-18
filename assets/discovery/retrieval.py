"""Permission-prefiltered search with independent exact, lexical and visual ranks."""

import hashlib
import json
import math
import os
import re
from pathlib import Path

import cv2
import numpy as np

from .cluster import similarities
from .documents import quantities
from .language import DomainModel, appearance, normalize, terms
from .media import VERSION, decode, visual

_FIELDS = {
    "assetId",
    "revisionId",
    "renditionId",
    "name",
    "role",
    "kind",
    "origin",
    "sha256",
    "mime",
    "metadata",
    "source",
    "width",
    "height",
    "bytes",
    "ordinal",
    "variantId",
    "packId",
    "skuId",
    "roleId",
    "lookId",
    "setId",
    "spaceId",
    "stateId",
    "viewId",
}


def _reference(image, region):
    base = decode(image)
    if region is None:
        return base
    if (
        not isinstance(region, list)
        or len(region) != 4
        or any(type(i) not in (float, int) or not 0 <= i <= 1 for i in region)
    ):
        raise ValueError("expected normalized [left, top, width, height]")
    x, y, w, h = region
    if w <= 0 or h <= 0 or x + w > 1 or y + h > 1:
        raise ValueError("region outside oriented image")
    return base.crop(
        (
            int(x * base.width),
            int(y * base.height),
            math.ceil((x + w) * base.width),
            math.ceil((y + h) * base.height),
        )
    )


def _descriptors(image):
    if min(image.size) < 32:
        return None, None
    image.thumbnail((1100, 1100))
    pixels = np.asarray(image.convert("L"))
    return cv2.ORB_create(nfeatures=900, edgeThreshold=10).detectAndCompute(pixels, None)


def _local(reference, image):
    """Ratio-tested Hamming matches followed by geometric verification."""
    p, a = reference
    q, b = _descriptors(image)
    if a is None or b is None or min(len(a), len(b)) < 6:
        return 0, 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a, b, k=2)
    good = [m for m, n in pairs if m.distance < 0.75 * n.distance]
    if len(good) < 6:
        return 0, 0
    src = np.float32([p[m.queryIdx].pt for m in good])
    dst = np.float32([q[m.trainIdx].pt for m in good])
    homography, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 4)
    if homography is None or inliers is None:
        return 0, 0
    n = int(inliers.sum())
    return min(n / 20, 1) * n / len(good) if n >= 6 else 0, n


def _volume(value):
    if type(value) in (float, int):
        return float(value)
    if isinstance(value, dict):
        value = str(value.get("value", "")) + str(value.get("unit", ""))
    if isinstance(value, str):
        values = quantities(value)
        if len(values) == 1 and values[0]["unit"] == "mL":
            return values[0]["value"]
        if re.fullmatch(r"\d{1,8}(?:\.\d+)?", value):
            return float(value)
    return None


def _fields(candidate):
    analysis = candidate.get("analysis") or {}
    fields = {
        **(candidate.get("metadata") or {}),
        **{k: v for k, v in candidate.items() if k in _FIELDS and k != "metadata"},
    }
    fields.setdefault("view", fields.get("role"))
    fields.setdefault("skuId", fields.get("variantId"))
    fields.setdefault("width", analysis.get("width") or 0)
    fields.setdefault("height", analysis.get("height") or 0)
    return fields


def _matches(fields, key, wanted):
    if key in ("minWidth", "minHeight"):
        actual = fields.get(key[3:].lower())
        return type(actual) is int and actual >= wanted
    if key == "aspect":
        x, y = [int(n) for n in wanted.split(":")]
        return bool(
            fields["width"] and fields["height"] and fields["width"] * y == fields["height"] * x
        )
    actual = fields.get(key)
    if key in ("capacity", "capacityMl"):
        lhs = _volume(
            actual
            if actual is not None
            else fields.get("capacityMl" if key == "capacity" else "capacity")
        )
        rhs = _volume(wanted)
        if lhs is not None and rhs is not None:
            return lhs == rhs
    if isinstance(actual, list):
        return any(type(v) is type(wanted) and v == wanted for v in actual)
    return type(actual) is type(wanted) and actual == wanted


def _admissible(fields, must, analysis):
    if not all(_matches(fields, k, v) for k, v in must.items()):
        return False
    capacity = _volume(
        must.get(
            "capacity", must.get("capacityMl", fields.get("capacity", fields.get("capacityMl")))
        )
    )
    if capacity is not None:
        detected = {v["value"] for v in quantities(analysis.get("text", "")) if v["unit"] == "mL"}
        if detected and detected != {capacity}:
            return False
    return True


def _validate(query):
    if not isinstance(query, dict):
        raise ValueError("invalid query")
    limit = query.get("limit", 20)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid limit")
    for key in ("text", "q", "intent"):
        value = query.get(key, "")
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError("invalid search text")
    if not isinstance(query.get("reference", {}), dict):
        raise ValueError("invalid reference")
    if query.get("scope", "authorized-library") != "authorized-library":
        raise ValueError("only local inventory is searchable here")
    for group in ("must", "prefer"):
        values = query.get(group, {})
        if not isinstance(values, dict) or len(values) > 40:
            raise ValueError("invalid constraints")
        for k, v in values.items():
            if not isinstance(k, str) or not k or type(v) not in (str, float, int, bool) or v == "":
                raise ValueError("expected scalar constraints")
            if k in ("minWidth", "minHeight") and (type(v) is not int or v <= 0):
                raise ValueError("minimum dimensions must be positive integers")
            if k == "aspect" and (
                not isinstance(v, str) or not re.fullmatch(r"[1-9]\d{0,4}:[1-9]\d{0,4}", v)
            ):
                raise ValueError("invalid aspect")
    if query.get("intent") == "same-product-new-package":
        must = query.get("must", {})
        if not must.get("packId") or not (must.get("skuId") or must.get("variantId")):
            raise ValueError("specify exact target SKU and package")


def _configured_model():
    path = os.getenv("ASSETS_RETRIEVAL_MODEL")
    if not path:
        return None
    try:
        with Path(path).open("rb") as stream:
            return DomainModel.load(stream, os.getenv("ASSETS_RETRIEVAL_DIGEST", ""))
    except OSError as exc:
        raise ValueError("cannot read retrieval model") from exc


def _add_vectors(rows, query, name):
    visual_rows = [row for row in rows if row["features"].get("version") == VERSION]
    if not visual_rows:
        return
    values, mode = similarities(query, [r["features"]["vector"] for r in visual_rows])
    for r, score in zip(visual_rows, values, strict=True):
        r["signals"][name] = round(float(max(0, min(1, score))), 6)
        r["engine"] = mode


def _fuse(rows, weights):
    for row in rows:
        row["ranks"] = {}
        row["score"] = 0.0
    for name, weight in weights.items():
        ordered = sorted(rows, key=lambda r: -r["signals"].get(name, 0))
        place, last = 0, None
        for i, row in enumerate(ordered, 1):
            value = row["signals"].get(name, 0)
            if value <= 0:
                break
            if value != last:
                place, last = i, value
            row["ranks"][name] = place
            # Weight reciprocal ranks by confidence to avoid rewarding a lone weak match.
            row["score"] += weight * (0.4 + 0.6 * value) * 11 / (10 + place)
    rows.sort(key=lambda r: (-r["score"], r["candidate"]["renditionId"]))


def _similar(a, b):
    f, g = a["features"], b["features"]
    if a["candidate"].get("sha256") and a["candidate"]["sha256"] == b["candidate"].get("sha256"):
        return True
    if not f.get("hash") or not g.get("hash") or f["version"] != g["version"]:
        return False
    return (int(f["hash"], 16) ^ int(g["hash"], 16)).bit_count() <= 5 and np.dot(
        f["vector"], g["vector"]
    ) >= 0.96


def rank(
    query: dict,
    candidates: list[dict],
    reference: bytes | None = None,
    *,
    model: DomainModel | None = None,
) -> list[dict]:
    """Consume only visible, scoped records. Returned IDs are hints, never download tickets."""
    _validate(query)
    must, prefer = query.get("must", {}), query.get("prefer", {})
    text = normalize((query.get("text") or query.get("q", "")).strip())
    tokens, concepts = terms(text)
    reference_spec = query.get("reference", {})
    region = reference_spec.get("regionNormalized", query.get("regionNormalized"))
    if reference is None and (reference_spec or region is not None):
        raise ValueError("missing reference data")
    image = _reference(reference, region) if reference is not None else None
    reference_hash = hashlib.sha256(reference).hexdigest() if reference else None
    rows = []
    for candidate in candidates:
        fields = _fields(candidate)
        analysis = candidate.get("analysis") or {}
        if not _admissible(fields, must, analysis):
            continue
        if query.get("intent") == "same-product-new-package" and (
            candidate["renditionId"] == reference_spec.get("renditionId")
            or (reference is not None and reference_hash == candidate.get("sha256"))
        ):
            continue
        signals = {}
        if query.get("intent") == "source" and reference_hash:
            signals["sameBytes"] = int(reference_hash == candidate.get("sha256"))
        features = analysis.get("features") or {}
        if text:
            content = normalize(
                " ".join(
                    [
                        str(fields.get("name", "")),
                        json.dumps(list(fields.values()), ensure_ascii=False)[:20000],
                        analysis.get("text", "")[:20000],
                    ]
                )
            )
            t, c = terms(content)
            c.update(appearance(features, fields["width"], fields["height"]))
            signals["exact"] = int(text in content)
            signals["text"] = len(tokens & t) / max(1, len(tokens))
            signals["semantic"] = len(concepts & c) / max(1, len(concepts))
        if prefer:
            signals["prefer"] = sum(_matches(fields, k, v) for k, v in prefer.items()) / len(prefer)
        if must:
            signals["must"] = 1
        rows.append(
            {
                "candidate": candidate,
                "signals": signals,
                "features": features,
                "view": fields.get("view"),
            }
        )
    if text and rows:
        model = model or _configured_model()
        encoded = model.encode(text) if model is not None else None
        if encoded is not None:
            _add_vectors(rows, encoded, "domain")
    if image is not None:
        _add_vectors(rows, visual(image)["vector"], "visual")
    if text or image is not None:
        rows = [
            r
            for r in rows
            if any(v > 0 for k, v in r["signals"].items() if k not in {"must", "prefer"})
        ]
    weights = {
        "must": 0.1,
        "exact": 1,
        "text": 0.75,
        "semantic": 1.1,
        "prefer": 0.6,
        "visual": 1.5,
        "local": 1.7,
        "domain": 1.25,
        "sameBytes": 5,
    }
    if query.get("intent") in {"style", "similar", "composition", "构图"}:
        weights.update(visual=2.5, local=0.5)
    _fuse(rows, weights)
    if image is not None:
        features = _descriptors(image)
        for row in rows[:5]:
            candidate = row["candidate"]
            if not candidate.get("load") or not candidate.get("mime", "image/").startswith(
                "image/"
            ):
                continue
            local, count = _local(features, decode(candidate["load"]()))
            row["signals"]["local"] = local
            row["inliers"] = count
        _fuse(rows, weights)
    results, selected, deferred, seen_views = [], [], [], set()
    for row in rows:
        if len(selected) >= query.get("limit", 20):
            break
        duplicate = next((r for r in selected if _similar(r, row)), None)
        if duplicate:
            row["nearDuplicateOf"] = duplicate["candidate"]["renditionId"]
        view = str(row["view"])
        if duplicate or (query.get("diverseViews") and view in seen_views):
            deferred.append(row)
        else:
            selected.append(row)
            seen_views.add(view)
    for row in (selected + deferred)[: query.get("limit", 20)]:
        item = {k: v for k, v in row["candidate"].items() if k in _FIELDS}
        item.update(
            score=round(row["score"], 6),
            ranks=row["ranks"],
            signals={k: round(v, 5) for k, v in row["signals"].items()},
            reasons=list(row["ranks"]),
        )
        for k in ("nearDuplicateOf", "engine", "inliers"):
            if k in row:
                item[k] = row[k]
        if "domain" in row["signals"]:
            item["modelVersion"] = model.version
        results.append(item)
    return results
