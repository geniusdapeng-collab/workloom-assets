"""External connectors are exercised through bounded fakes in the default test suite."""

import io
import json

import httpx
import pytest
from PIL import Image

from assets.discovery import download, external
from assets.discovery import sources as src

COMMONS = "https://upload.wikimedia.org/wikipedia/commons/a/a0/Moon.jpg"
NASA = "https://images-assets.nasa.gov/image/ID/ID~orig.jpg"


@pytest.mark.parametrize(
    ("source", "payload", "address"),
    [
        (
            "commons",
            {
                "query": {
                    "pages": [
                        {
                            "pageid": 1,
                            "title": "月亮",
                            "imageinfo": [
                                {
                                    "url": COMMONS + "?utm_source=wiki",
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Moon.jpg",
                                    "extmetadata": {"Artist": {"value": "<b>photo</b>"}},
                                }
                            ],
                        }
                    ]
                }
            },
            COMMONS,
        ),
        (
            "nasa",
            {
                "collection": {
                    "items": [
                        {
                            "data": [{"nasa_id": "ID", "title": "Moon", "photographer": "photo"}],
                            "links": [{"href": NASA, "width": 2000, "render": "image"}],
                        }
                    ]
                }
            },
            NASA,
        ),
        (
            "openverse",
            {
                "results": [
                    {
                        "id": "a",
                        "creator": "photo",
                        "title": "Moon",
                        "url": COMMONS,
                        "foreign_landing_url": "javascript:alert(1)",
                    }
                ]
            },
            COMMONS,
        ),
    ],
)
def test_connectors_normalize_search_and_download(monkeypatch, source, payload, address):
    image = io.BytesIO()
    Image.new("RGB", (80, 50), "white").save(image, format="JPEG")
    seen = []

    def read(url, params, limit):
        seen.append(url)
        if params:
            assert (params.get("gsrsearch") or params.get("q")) == "moon"
            return json.dumps(payload).encode(), "application/json"
        return image.getvalue(), "image/jpeg"

    monkeypatch.setattr(src, "_read", read)
    report = external(source, "moon", 1)
    assert report["status"] == "ok"
    row = report["candidates"][0]
    assert row["author"] == "photo" and row["downloadable"] and row["url"] == address
    if source == "openverse":
        assert row["page"] is None and "Openverse" in report["notice"]
    assert download(source, row) == (image.getvalue(), "image/jpeg")
    assert seen == [src.ENDPOINTS[source], address]


@pytest.mark.parametrize(
    "url",
    [
        "http://upload.wikimedia.org/wikipedia/commons/a/a0/Moon.jpg",
        "https://127.0.0.1/image/A/A.jpg",
        "https://user@upload.wikimedia.org/wikipedia/commons/a/a0/Moon.jpg",
        "https://upload.wikimedia.org.example.com/wikipedia/commons/a/a0/Moon.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/a/a0/%2e%2e/x.png",
        COMMONS + "?x=a.jpg",
        COMMONS + ".svg",
        NASA,
    ],
)
def test_source_is_validated_before_download(url, monkeypatch):
    def never(*_):
        raise AssertionError("invalid URL must not be fetched")

    monkeypatch.setattr(src, "_read", never)
    with pytest.raises(ValueError):
        download("commons", {"source": "commons", "url": url})


def test_dns_private_addresses_fail_closed(monkeypatch):
    monkeypatch.setattr(
        src.socket, "getaddrinfo", lambda *args, **kw: [(0, 0, 0, 0, ("10.0.0.1", 443))]
    )
    with pytest.raises(ValueError, match="non-public"):
        download("commons", {"source": "commons", "url": COMMONS})


@pytest.mark.parametrize(
    ("value", "status"),
    [
        (None, "empty"),
        (429, "limited"),
        (503, "unavailable"),
        (302, "unavailable"),
        ("timeout", "unavailable"),
        ("malformed", "invalid-response"),
    ],
)
def test_distinct_empty_throttle_timeout_error_no_retries(monkeypatch, value, status):
    calls = []

    def read(url, params, limit):
        calls.append(url)
        if value is None:
            return b'{"batchcomplete":true}', "application/json"
        if value == "malformed":
            return b'{"error":{"code":"badquery"}}', "application/json"
        if value == "timeout":
            raise httpx.ReadTimeout("timeout")
        httpx.Response(
            value, request=httpx.Request("GET", url), headers={"Retry-After": "40"}
        ).raise_for_status()

    monkeypatch.setattr(src, "_read", read)
    outcome = external("commons", "moon", 2)
    assert outcome["status"] == status and not outcome["candidates"] and len(calls) == 1
    if value == 429:
        assert outcome["retryAfter"] == 40


@pytest.mark.parametrize(
    ("source", "query", "count"),
    [
        ("other", "word", 5),
        ("commons", "", 3),
        ("nasa", "a" * 81, 2),
        ("commons", "public", 0),
        ("nasa", "https://untrusted.example/url", 1),
        ("openverse", "tag", 21),
    ],
)
def test_invalid_query(source, query, count):
    with pytest.raises(ValueError):
        external(source, query, count)


def test_reject_oversized_stream_and_forged_content(monkeypatch):
    monkeypatch.setattr(src, "_address", lambda host: "8.8.8.8")
    monkeypatch.delenv("ASSETS_DISCOVERY_PROXY", raising=False)
    client = httpx.Client

    def fake(req):
        assert req.extensions["sni_hostname"] == "upload.wikimedia.org"
        assert req.headers["host"] == "upload.wikimedia.org"
        return httpx.Response(200, headers={"content-length": str(18 << 20)})

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(fake), **kw)
    )
    with pytest.raises(ValueError, match="length"):
        download("commons", {"source": "commons", "url": COMMONS})
    monkeypatch.setattr(src, "_read", lambda *_: (b"<html>", "image/jpeg"))
    with pytest.raises(ValueError):
        download("commons", {"source": "commons", "url": COMMONS})
