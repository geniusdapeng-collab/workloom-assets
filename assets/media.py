"""Private, content-addressed objects and provenance. No copyright gate."""

import base64
import os
import re
import tempfile

from fastapi import Response

from .core import digest, integer, now, require, storage, string, uid

MIMES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "application/pdf",
    "text/csv",
    "text/plain",
    "text/html",
    "video/mp4",
    "audio/wav",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAX_BYTES = 32 * 1024 * 1024


def location(s, sha):
    require(re.fullmatch("[a-f0-9]{64}", sha))
    return storage() / "objects" / digest(s.scope) / sha[:2] / sha


def read(s, m):
    path = location(s, m["sha256"])
    require(
        path.is_file() and path.stat().st_size == m["bytes"],
        "MISSING_OBJECT",
        "副本缺失或长度异常",
        503,
    )
    data = path.read_bytes()
    require(digest(data) == m["sha256"], "INTEGRITY_FAILURE", "文件校验失败，已停止交付", 503)
    return data


def store_media(s, data, mime, origin, role, source, metadata=None, parents=(), owner=None):
    from .discovery import extract, index

    require(0 < len(data) <= MAX_BYTES, "SIZE_LIMIT", "文件为空或超过 32 MiB", 413)
    analysis = (
        {}
        if mime == "model/gltf-binary"
        else extract(data, mime, ocr=origin in ("photo", "web", "document", "illustration"))
    )
    rid = uid("media")
    sha = digest(data)
    path = location(s, sha)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            require(
                digest(path.read_bytes()) == sha, "OBJECT_DAMAGED", "重复文件与原件校验不符", 503
            )
    s.lock("content", sha)
    previous = s.query("media", "body->>'sha256'=%s", [sha], 1)
    record = {
        "renditionId": rid,
        "sourceId": rid,
        "origin": origin,
        "mime": mime,
        "role": role,
        "source": source,
        "sha256": sha,
        "bytes": len(data),
        "metadata": metadata or {},
        "analysis": analysis,
        "createdAt": now(),
        "parents": list(parents),
        "createdBy": owner or s.actor,
        "duplicateOf": previous[0]["renditionId"] if previous else None,
    }
    record["synthetic"] = origin in ("generated", "composite", "illustration") or any(
        s.find("media", pid).get("synthetic") for pid in parents
    )
    if previous and previous[0].get("synthetic"):
        record["synthetic"] = True
        if origin == "photo":
            record["origin"] = "illustration"
    if origin in ("generated", "composite") and mime.startswith("image/"):
        record["owner"] = owner or s.actor
    s.add("media", rid, record)
    index.add(s, record)
    for pid in parents:
        s.link(rid, pid, "input")
    return record


def upload(s, b, **_):
    if b.get("mime") == "audio/x-wav":
        b["mime"] = "audio/wav"
    size = integer(b["bytes"], 1, 2**42)
    require(size <= MAX_BYTES, "SIZE_LIMIT", "文件超过 32 MiB", 413)
    require(b["mime"] in MIMES, "FORMAT", "不支持该文件类型", 415)
    require(b["origin"] in ("photo", "document", "recording", "illustration"))
    require(b["origin"] != "photo" or b["mime"].startswith("image/"))
    require(re.fullmatch("[0-9a-f]{64}", b["sha256"]))
    key = uid("upload")
    s.add(
        "upload",
        key,
        dict(
            uploadId=key,
            actor=s.actor,
            name=string(b["name"], 300),
            source=string(b.get("source") or "用户上传", 500),
            origin=b["origin"],
            mime=b["mime"],
            bytes=size,
            sha256=b["sha256"],
        ),
    )
    return {"uploadId": key}


def complete(s, b, id, **_):
    up = s.find("upload", id, True)
    require(up["actor"] == s.actor, "PRIVATE", "该上传会话不可见", 404)
    data = base64.b64decode(b["base64"], validate=True)
    require(
        len(data) == up["bytes"] and digest(data) == up["sha256"], "DIGEST", "上传内容和声明不一致"
    )
    if "result" in up:
        return s.find("media", up["result"])
    m = store_media(s, data, up["mime"], up["origin"], "source", up["source"], {"name": up["name"]})
    up["result"] = m["renditionId"]
    s.save("upload", id, up)
    return m


def binary(s, mid):
    m = s.find("media", mid)
    mime = m["mime"]
    return Response(
        read(s, m),
        media_type=mime
        if mime.startswith(("image/", "audio/", "video/"))
        else "application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "ETag": m["sha256"],
        },
    )


def import_result(s, b, **_):
    from .discovery import download

    job = s.find("job", b["jobId"])
    step = next(
        (x for x in job["steps"] if x["key"] == b["key"] and x["operation"] == "external-search"),
        None,
    )
    require(step and step.get("report"), "NOT_READY", "检索尚未返回", 409)
    report = step["report"]
    row = report["candidates"][integer(b["index"], 0, len(report["candidates"]) - 1)]
    data, mime = download(report["source"], row)
    return store_media(
        s,
        data,
        mime,
        "web",
        "source",
        row.get("page") or row["url"],
        {"attribution": row, "jobId": b["jobId"]},
    )
