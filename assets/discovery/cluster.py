"""Exact, stateless visual scoring shards. No text, IDs or files cross this boundary."""

import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx
import numpy as np

DTYPE = np.dtype("<f4")
HEADER = struct.Struct("!II")
MAX_BYTES = 8 << 20
MAX_ROWS = 2048
MAX_COLUMNS = 1024


def _sign(key, *pieces):
    signer = hmac.new(key, digestmod=hashlib.sha256)
    for piece in pieces:
        signer.update(piece)
    return signer.hexdigest()


def _key():
    key = os.getenv("ASSETS_SEARCH_KEY", "").encode()
    if len(key) < 32:
        raise ValueError("search worker key must be at least 32 bytes")
    return key


def _evaluate(body):
    if not HEADER.size < len(body) <= MAX_BYTES:
        raise ValueError("invalid matrix")
    rows, width = HEADER.unpack_from(body)
    if (
        not 1 <= rows <= MAX_ROWS
        or not 1 <= width <= MAX_COLUMNS
        or len(body) != HEADER.size + DTYPE.itemsize * (rows + 1) * width
    ):
        raise ValueError("invalid matrix shape")
    matrix = np.frombuffer(body, DTYPE, offset=HEADER.size).reshape((rows + 1, width))
    if not np.isfinite(matrix).all() or np.max(np.abs(matrix)) > 2:
        raise ValueError("invalid embedding")
    return (matrix[1:] @ matrix[0]).astype(DTYPE).tobytes()


def create_worker():
    """Create a worker without the business service, file store or DB credentials."""
    from fastapi import FastAPI, Request, Response

    key = _key()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/score")
    async def score(request: Request):
        tag = request.headers.get("x-request", "")
        signed = request.headers.get("x-signature", "")
        if (
            not re.fullmatch(r"\d{10}\.[a-f0-9]{32}", tag)
            or abs(int(tag[:10]) - time.time()) > 30
            or not re.fullmatch(r"[a-f0-9]{64}", signed)
        ):
            return Response(status_code=403)
        body = bytearray()
        async for block in request.stream():
            if len(body) + len(block) > MAX_BYTES:
                return Response(status_code=413)
            body.extend(block)
        if not hmac.compare_digest(_sign(key, tag.encode(), body), signed):
            return Response(status_code=403)
        try:
            output = _evaluate(body)
        except ValueError:
            return Response(status_code=422)
        return Response(
            output,
            media_type="application/octet-stream",
            headers={"x-signature": _sign(key, signed.encode(), output)},
        )

    return app


def _send(url, query, matrix, key):
    body = HEADER.pack(len(matrix), len(query)) + query.tobytes() + matrix.tobytes()
    tag = f"{int(time.time())}.{secrets.token_hex(16)}"
    signed = _sign(key, tag.encode(), body)
    headers = {
        "x-request": tag,
        "x-signature": signed,
        "content-type": "application/octet-stream",
        "accept-encoding": "identity",
    }
    with httpx.stream(
        "POST",
        url + "/score",
        content=body,
        headers=headers,
        timeout=4,
        trust_env=False,
        follow_redirects=False,
    ) as r:
        r.raise_for_status()
        size = DTYPE.itemsize * len(matrix)
        if r.headers.get("content-length") != str(size):
            raise ValueError("incomplete scores")
        output = r.read()
        if not hmac.compare_digest(
            _sign(key, signed.encode(), output),
            r.headers.get("x-signature", "").encode().decode("ascii"),
        ):
            raise ValueError("bad score signature")
        return np.frombuffer(output, DTYPE)


def similarities(query, vectors):
    """Map a permission-filtered matrix, restore order, fall back to local exact search."""
    q = np.asarray(query, dtype=DTYPE)
    matrix = np.asarray(vectors, dtype=DTYPE)
    addresses = [
        a.strip().rstrip("/")
        for a in os.getenv("ASSETS_SEARCH_WORKERS", "").split(",")
        if a.strip()
    ]
    if not addresses or not len(matrix):
        return (matrix @ q if len(matrix) else np.empty(0)), "local"
    if len(addresses) > 16:
        raise ValueError("too many workers")
    for address in addresses:
        parts = urlsplit(address)
        if (
            not parts.hostname
            or parts.username
            or parts.path
            or parts.query
            or parts.fragment
            or not (
                parts.scheme == "https"
                or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"))
            )
        ):
            raise ValueError("search workers require HTTPS or loopback")
    key = _key()
    size = min(
        MAX_ROWS,
        (MAX_BYTES - HEADER.size) // (len(q) * DTYPE.itemsize) - 1,
        (len(matrix) + len(addresses) - 1) // len(addresses),
    )
    if size < 1:
        raise ValueError("invalid query dimensions")

    def shard(i):
        batch = matrix[i * size : (i + 1) * size]
        try:
            return _send(addresses[i % len(addresses)], q, batch, key), True
        except (ValueError, OSError, httpx.HTTPError):
            return batch @ q, False

    with ThreadPoolExecutor(max_workers=len(addresses)) as pool:
        parts = list(pool.map(shard, range((len(matrix) + size - 1) // size)))
    return np.concatenate([p[0] for p in parts]), "distributed" if all(
        p[1] for p in parts
    ) else "local-fallback"
