"""Narrow public search adapters. Keep query, candidate and download separate."""

import hashlib
import ipaddress
import json
import os
import re
import socket
import time
from urllib.parse import quote, unquote, urlsplit

import httpx

from .documents import VisibleHTML
from .media import MIMES, decode

ENDPOINTS = {
    "commons": "https://commons.wikimedia.org/w/api.php",
    "nasa": "https://images-api.nasa.gov/search",
    "openverse": "https://api.openverse.org/v1/images/",
}
_COMMONS = r"upload\.wikimedia\.org/wikipedia/commons/(?:thumb/)?[a-f0-9]/[a-f0-9]{2}/[^?#\\]+"
_NASA = r"images-assets\.nasa\.gov/image/[\w.-]+/[\w.~%-]+"
_FLICKR = r"(?:live|farm\d+)\.staticflickr\.com/\d+/[\w.-]+"
_ALLOWED = {
    "commons": _COMMONS,
    "nasa": _NASA,
    "openverse": f"(?:{_COMMONS}|{_FLICKR}|{_NASA})",
}
_AGENT = "WorkLoomAssets/0.1 (+https://github.com/geniusdapeng-collab/workloom-assets)"


def _eligible(source, url):
    if source not in _ALLOWED or not isinstance(url, str) or len(url) > 2048:
        return False
    if not re.fullmatch("https://" + _ALLOWED[source], url):
        return False
    path = unquote(urlsplit(url).path)
    if re.search(r"[\x00-\x1f\\?#%]", path) or set(path.split("/")) & {"..", "."}:
        return False
    return bool(re.search(r"\.(jpe?g|webp|png)$", path, re.I))


def _address(domain: str) -> str:
    # Pin the IP used by transport to the public address we actually checked.
    raw = socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(row[4][0]) for row in raw]
    if not addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses
    ):
        raise ValueError("non-public network address")
    return str(min(addresses, key=lambda a: a.version))


def _read(url, params, limit):
    host = urlsplit(url).hostname
    headers = {"User-Agent": _AGENT, "Accept-Encoding": "identity", "Host": host}
    proxy = os.getenv("ASSETS_DISCOVERY_PROXY") or None
    if proxy:
        if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", proxy):
            raise ValueError("expected a trusted local egress proxy")
        # A local CONNECT proxy must enforce its own DNS egress policy.
        if url not in ENDPOINTS.values():
            _address(host)
        target = url
    else:
        target = httpx.URL(url).copy_with(host=_address(host))
    started = time.monotonic()
    with httpx.Client(trust_env=False, proxy=proxy, timeout=httpx.Timeout(9, connect=6)) as client:
        with client.stream(
            "GET",
            target,
            headers=headers,
            params=params,
            extensions={"sni_hostname": host},
            follow_redirects=False,
        ) as response:
            response.raise_for_status()
            length = response.headers.get("content-length")
            if response.headers.get("content-encoding", "identity").lower() != "identity" or (
                length is not None and int(length) > limit
            ):
                raise ValueError("unexpected encoding or content length")
            chunks = bytearray()
            for chunk in response.iter_raw(64 * 1024):
                if len(chunks) + len(chunk) > limit:
                    raise ValueError("remote file too large")
                if time.monotonic() - started > 20:
                    raise httpx.ReadTimeout("transfer timed out")
                chunks.extend(chunk)
            return bytes(chunks), response.headers.get("content-type", "").split(";")[
                0
            ].strip().lower()


def _plain(value):
    if not isinstance(value, str):
        return ""
    parser = VisibleHTML()
    parser.feed(value[:4096])
    parser.close()
    return " ".join("".join(parser.parts).split())[:512]


def _entries(source, data):
    if source == "commons":
        if "error" in data:
            raise ValueError("Commons API error")
        if "query" not in data and "batchcomplete" not in data:
            raise ValueError("missing Commons payload")
        for page in sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0)):
            if not page.get("imageinfo"):
                continue
            image = page["imageinfo"][0]
            extra = image.get("extmetadata", {})
            yield (
                page["pageid"],
                page["title"],
                image["url"].split("?", 1)[0],
                image.get("descriptionurl"),
                extra.get("Artist", {}).get("value", image.get("user")),
                extra.get("DateTimeOriginal", {}).get("value"),
                image,
            )
    elif source == "nasa":
        for item in data["collection"]["items"]:
            row = item["data"][0]
            links = [
                link_item
                for link_item in item.get("links", [])
                if link_item.get("render") == "image" and _eligible(source, link_item.get("href"))
            ]
            if not links:
                continue
            link = max(links, key=lambda link_item: link_item.get("width") or 0)
            yield (
                row["nasa_id"],
                row.get("title"),
                link["href"],
                "https://images.nasa.gov/details/" + quote(row["nasa_id"], safe=""),
                row.get("photographer", row.get("center")),
                row.get("date_created"),
                link,
            )
    else:
        for row in data["results"]:
            yield (
                row["id"],
                row.get("title"),
                row["url"],
                row.get("foreign_landing_url"),
                row.get("creator"),
                None,
                row,
            )


def _safe_page(page):
    if not isinstance(page, str) or len(page) > 2048 or re.search(r"[\x00-\x20\\]", page):
        return None
    parts = urlsplit(page)
    if (
        parts.scheme == "https"
        and not parts.username
        and parts.port in (443, None)
        and parts.hostname
        in {"commons.wikimedia.org", "www.flickr.com", "flickr.com", "images.nasa.gov"}
    ):
        return page
    return None


def _query(source, query, limit):
    if source == "commons":
        return {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url|size|user|extmetadata",
            "iiextmetadatafilter": "Artist|DateTimeOriginal",
            "format": "json",
            "formatversion": 2,
        }
    if source == "nasa":
        return {"q": query, "media_type": "image", "page_size": limit}
    return {"q": query, "page_size": limit, "mature": "false"}


def external(source: str, query: str, limit: int = 8) -> dict:
    """One approved public text request. No implicit retries or private image upload."""
    if (
        not isinstance(source, str)
        or source not in ENDPOINTS
        or type(limit) is not int
        or not 1 <= limit <= 20
    ):
        raise ValueError("unknown source or limit")
    if (
        not isinstance(query, str)
        or not query.strip()
        or len(query) > 80
        or re.search(r"[\x00-\x1f@:/\\]", query)
    ):
        raise ValueError("expected a short public search term")
    result = {
        "source": source,
        "status": "empty",
        "candidates": [],
        "queryHash": hashlib.sha256(query.encode()).hexdigest(),
    }
    if source == "openverse":
        result["notice"] = "使用 Openverse API 检索，Openverse 未为本应用背书。"
    try:
        data, _ = _read(ENDPOINTS[source], _query(source, query, limit), 2_000_000)
        rows = []
        seen = set()
        for n, (identity, title, url, page, author, date, meta) in enumerate(
            _entries(source, json.loads(data)), 1
        ):
            if not isinstance(url, str) or url in seen:
                continue
            seen.add(url)
            allowed = _eligible(source, url)
            rows.append(
                {
                    "source": source,
                    "id": str(identity)[:128],
                    "title": _plain(title),
                    "url": url if allowed else None,
                    "page": _safe_page(page),
                    "downloadable": allowed,
                    "author": _plain(author),
                    "date": _plain(date),
                    "width": int(meta.get("width") or 0),
                    "height": int(meta.get("height") or 0),
                    "rank": n,
                }
            )
            if len(rows) == limit:
                break
        result.update(status="ok" if rows else "empty", candidates=rows)
    except httpx.HTTPStatusError as exc:
        response = exc.response
        result.update(status="unavailable", reason=f"HTTP_{response.status_code}")
        if response.status_code == 429:
            wait = response.headers.get("retry-after", "")
            result.update(
                status="limited",
                retryAfter=min(int(wait), 86400) if wait.isdigit() and len(wait) < 8 else 60,
            )
    except httpx.TimeoutException:
        result.update(status="unavailable", reason="timeout")
    except (OSError, httpx.HTTPError):
        result.update(status="unavailable", reason="network")
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        RecursionError,
        OverflowError,
        AssertionError,
    ):
        result.update(status="invalid-response", reason="unexpected-payload")
    return result


def download(source: str, candidate: dict) -> tuple[bytes, str]:
    if (
        not isinstance(candidate, dict)
        or not isinstance(source, str)
        or candidate.get("source") != source
        or not _eligible(source, candidate.get("url"))
    ):
        raise ValueError("unsupported image source")
    try:
        data, mime = _read(candidate["url"], None, 16 * 1024 * 1024)
    except (OSError, httpx.HTTPError) as exc:
        raise ValueError("source download failed") from exc
    if mime not in MIMES:
        raise ValueError("unexpected image type")
    decode(data, mime)
    return data, mime
