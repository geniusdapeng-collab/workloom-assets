"""HTTP-only adapter with signature verification and ordered file retrieval."""

import base64
import json
import mimetypes
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .core import Problem, canonical, digest, future, require, string, uid


def retry_key(key):
    require(
        isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,150}", key),
        "KEY_REQUIRED",
        "请提供稳定的请求号",
    )
    return key


def private_directory(path):
    folder = Path(path)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = folder.lstat()
    require(
        not folder.is_symlink() and info.st_uid == os.getuid() and not info.st_mode & 0o077,
        "PRIVATE_PATH",
        "请指定当前用户独占的私有目录",
    )
    return folder.resolve()


def cache_file(folder, sha, data):
    """Publish only a complete immutable object, including concurrent downloads."""
    require(digest(data) == sha, "BYTES", "文件摘要不一致")
    path = folder / sha
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=folder) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                require(path.exists(), "CACHE", "缓存路径无效")
    require(
        not path.is_symlink()
        and path.is_file()
        and path.stat().st_size == len(data)
        and digest(path.read_bytes()) == sha,
        "CACHE",
        "私有缓存损坏",
    )
    return path


def verify(bundle, key):
    data = base64.b64decode(bundle["canonical"], validate=True)
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
        bytes.fromhex(bundle["signature"]), data
    )
    manifest = json.loads(data)
    require(
        manifest["schema"] == "asset.package/v1"
        and bundle["keyId"] == digest(key.lower())
        and digest(data) == bundle["manifestHash"]
        and canonical(bundle["manifest"]) == data
        and manifest["packageId"] == bundle["packageId"],
        "BAD_PACKAGE",
        "无法验证清单",
    )
    return manifest


class Client:
    def __init__(self, url=None, token=None, public_key=None):
        url = url or os.getenv("ASSETS_URL", "http://127.0.0.1:8790")
        parts = urlsplit(url)
        require(
            parts.hostname
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
            and parts.path in ("", "/")
            and (
                parts.scheme == "https"
                or parts.scheme == "http"
                and parts.hostname in ("127.0.0.1", "::1", "localhost")
            ),
            "ENDPOINT",
            "只能使用本机或 HTTPS 服务",
        )
        self.http = httpx.Client(
            base_url=url,
            timeout=60,
            trust_env=False,
            follow_redirects=False,
            headers={"Authorization": "Bearer " + (token or os.environ["ASSETS_TOKEN"])},
        )
        self.key = public_key or os.getenv("ASSETS_PUBLIC_KEY")

    def call(self, path, body=None, key=None, etag=None, binary=False):
        require(re.fullmatch(r"[a-zA-Z0-9_/-]+", path) and not path.startswith("/"))
        headers = {"Idempotency-Key": retry_key(key) if key is not None else uid("call")}
        if etag:
            headers["If-Match"] = etag
        res = self.http.request(
            "PATCH" if etag else "POST" if body is not None else "GET",
            "/v1/" + path,
            headers=headers,
            json=body,
        )
        if not res.is_success:
            raise Problem(
                res.status_code,
                res.json().get("code", "HTTP"),
                res.json().get("message", "请求失败"),
            )
        return res.content if binary else res.json()

    def upload(self, path, origin, key):
        source = Path(path)
        require(source.is_file(), "FORMAT", "请指定常规文件")
        with source.open("rb") as stream:
            data = stream.read(32 * 1024**2 + 1)
        require(0 < len(data) <= 32 * 1024**2, "SIZE_LIMIT", "文件为空或超过 32 MiB", 413)
        mime = mimetypes.guess_type(str(path))[0]
        request = dict(
            bytes=len(data), mime=mime, sha256=digest(data), origin=origin, name=Path(path).name
        )
        up = self.call("uploads", request, key + ".open")
        return self.call(
            "uploads/" + up["uploadId"] + "/complete",
            {"base64": base64.b64encode(data).decode()},
            key + ".body",
        )

    def fetch(self, bundle, use_id, action, key, *, context=None):
        me = self.call("me")
        manifest = verify(bundle, self.key or me["publicKey"])
        require(
            me["actor"] == manifest["actor"] and me["consumer"] == manifest["consumer"],
            "AUDIENCE",
            "接收身份不匹配",
        )
        if context:
            require(
                all(manifest[k] == v for k, v in context.items()),
                "CONTEXT",
                "清单用途、通道或项目不匹配",
            )
        use_id = string(use_id)
        action_hash = digest(action)
        decision = self.call(
            "packages/" + manifest["packageId"] + "/authorize",
            dict(useId=use_id, manifestHash=bundle["manifestHash"], actionHash=action_hash),
            key,
        )
        expected = [m for it in manifest["items"] for m in it["candidates"]]
        require(
            decision["useId"] == use_id
            and decision["actionHash"] == action_hash
            and future(decision["expiresAt"])
            and all(
                decision[k] == manifest[k]
                for k in (
                    "packageId",
                    "actor",
                    "consumer",
                    "purpose",
                    "contextRef",
                    "channel",
                    "region",
                    "provider",
                )
            )
            and len(expected) == len(decision["files"]),
            "DECISION",
            "授权已过期或与本次使用不匹配",
        )
        result = []
        for item, handle in zip(expected, decision["files"], strict=True):
            rid = item["renditionId"]
            path = "decisions/" + decision["decisionId"] + "/files/" + rid
            require(
                handle["renditionId"] == rid and handle["path"] == "/v1/" + path,
                "ORDER",
                "交付顺序有变",
            )
            data = self.call(path, binary=True)
            require(
                digest(data) == item["sha256"] and len(data) == item["bytes"],
                "BYTES",
                "文件摘要不一致",
            )
            result.append((item, data))
        return manifest, decision, result
