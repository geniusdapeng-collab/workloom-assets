"""Retrieval acceptance tests with generated fixtures and a local scoring service."""

import hashlib
import io
import json
import secrets
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Thread
from time import monotonic, sleep

import httpx
import numpy as np
import pytest
import uvicorn
from PIL import Image

from assets.discovery import DomainModel, extract, rank
from assets.discovery.cluster import create_worker, similarities


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("ASSETS_SEARCH_WORKERS", raising=False)
    monkeypatch.delenv("ASSETS_RETRIEVAL_MODEL", raising=False)


def png(color):
    out = io.BytesIO()
    if isinstance(color, Image.Image):
        img = color
    else:
        img = Image.new("RGB", (320, 160), color)
    img.save(out, format="PNG")
    return out.getvalue()


def row(identity, color="red", name="货品", **fields):
    data = png(color)
    return {
        "assetId": "A",
        "revisionId": "v2",
        "renditionId": identity,
        "mime": "image/png",
        "role": "front",
        "kind": "product",
        "origin": "photo",
        "sha256": hashlib.sha256(data).hexdigest(),
        "name": name,
        "metadata": fields,
        "analysis": extract(data, "image/png", ocr=False),
        "load": lambda: data,
    }


def test_exact_new_pack_only_after_identity_capacity_and_ocr():
    def pack(key, color, sku, version, capacity):
        return row(key, color, skuId=sku, packId=version, capacity=capacity)

    old = pack("old", "red", "A", "2024", "350mL")
    bad = pack("wrong", "blue", "B", "2026", "600mL")
    mislabeled = pack("conflict", "green", "A", "2026", 350)
    mislabeled["analysis"]["text"] = "容量 600 毫升"
    new = pack("new", "#ff6600", "A", "2026", "0.35升")
    same_bytes = pack("same", "red", "A", "2026", 350)
    query = {
        "intent": "same-product-new-package",
        "reference": {"renditionId": "old"},
        "must": {
            "origin": "photo",
            "skuId": "A",
            "packId": "2026",
            "view": "front",
            "capacity": "350 mL",
        },
    }
    results = rank(query, [old, bad, mislabeled, same_bytes, new], old["load"]())
    assert [item["renditionId"] for item in results] == ["new"]
    assert "analysis" not in results[0] and "load" not in results[0]
    assert results[0]["ranks"]["must"] == 1
    json.dumps(results, allow_nan=False)


def test_semantic_bilingual_and_appearance():
    orchard = row("orchard", "green", "Apple harvest in rural village")
    cliff = row("cliff", "blue", "山峰日出")
    assert rank({"text": "田园采收"}, [cliff, orchard])[0]["renditionId"] == "orchard"
    assert rank({"q": "mountains dawn"}, [cliff, orchard])[0]["renditionId"] == "cliff"
    assert rank({"q": "蓝色"}, [orchard, cliff])[0]["renditionId"] == "cliff"
    assert rank({"q": "不存在的主题"}, [cliff]) == []


def test_hard_filter_runs_before_any_image_load_and_preference_cannot_override():
    shown = row("ok", location="A", clearArea="left")
    hidden = row("blocked", location="B", clearArea="right")

    def inaccessible():
        raise AssertionError("unauthorized candidate loaded")

    hidden["load"] = inaccessible
    combined = {
        "must": {"location": "A", "minHeight": 160, "minWidth": 320, "aspect": "2:1"},
        "prefer": {"clearArea": "right"},
    }
    assert rank(combined, [hidden, shown], png("red"))[0]["renditionId"] == "ok"
    assert rank({"must": {"minWidth": 321}}, [shown]) == []
    assert rank({"must": {"unknown": True}}, [shown]) == []


def test_region_geometric_reranking():
    rng = np.random.default_rng(10)
    texture = Image.fromarray(rng.integers(0, 256, (260, 260, 3), dtype=np.uint8))
    decoy = Image.fromarray(rng.integers(0, 256, (260, 260, 3), dtype=np.uint8))
    reference = Image.new("RGB", (520, 260), "white")
    reference.paste(texture, (260, 0))
    query = {"reference": {"regionNormalized": [0.5, 0, 0.5, 1]}}
    results = rank(query, [row("z", texture), row("a", decoy)], png(reference))
    assert results[0]["renditionId"] == "z"
    assert results[0]["ranks"]["local"] == 1 and results[0]["inliers"] >= 20


def test_duplicate_grouping_and_priority_of_complementary_views():
    group = [row("a"), row("b"), row("c", "blue"), row("d", "green", view="side")]
    result = rank({"diverseViews": True}, group)
    assert [r["renditionId"] for r in result] == ["a", "d", "b", "c"]
    assert result[2]["nearDuplicateOf"] == "a"
    assert rank({"limit": 2, "diverseViews": True}, group) == result[:2]


@pytest.mark.parametrize(
    "query",
    [
        {"must": {"x": []}},
        {"must": {"aspect": "9:0"}},
        {"prefer": {"minHeight": False}},
        {"scope": "all"},
        {"limit": 101},
        {"limit": 0},
        {"limit": True},
        {"must": None},
        {"text": []},
        {"intent": "same-product-new-package"},
        {"reference": {"renditionId": "missing"}},
    ],
)
def test_invalid_query(query):
    with pytest.raises(ValueError):
        rank(query, [])


@pytest.mark.parametrize(
    "region", [[0, 0, 0, 1], [0, 1, 1, 0.1], [-0.1, 0, 1, 1], [True, 0, 1, 1], [0, 1]]
)
def test_invalid_crops(region):
    with pytest.raises(ValueError):
        rank({"reference": {"regionNormalized": region}}, [], png("red"))


def test_domain_training_retrieves_held_out_tints_and_binds_digest(tmp_path, monkeypatch):
    train = [
        ("绯霞", row("train-a", "red")["analysis"]["features"]),
        ("靛潮", row("train-b", "blue")["analysis"]["features"]),
    ]
    model = DomainModel.train(train)
    inventory = [row("a", "#0010ef"), row("b", "#fd1122")]
    assert rank({"text": "绯霞"}, inventory) == []
    assert rank({"text": "绯霞"}, inventory, model=model)[0]["renditionId"] == "b"
    path = tmp_path / "weights.bin"
    with path.open("wb") as stream:
        model.save(stream)
    monkeypatch.setenv("ASSETS_RETRIEVAL_MODEL", str(path))
    monkeypatch.setenv("ASSETS_RETRIEVAL_DIGEST", model.version)
    result = rank({"text": "靛潮"}, inventory)[0]
    assert result["renditionId"] == "a" and result["modelVersion"] == model.version
    monkeypatch.setenv("ASSETS_RETRIEVAL_DIGEST", "wrong")
    with pytest.raises(ValueError, match="digest"):
        rank({"text": "靛潮"}, inventory)


@contextmanager
def worker():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        config = uvicorn.Config(create_worker(), log_config=None, access_log=False, ws="none")
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 5
            while not server.started and monotonic() < deadline:
                sleep(0.02)
            assert server.started
            yield url
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def test_two_real_scoring_nodes_auth_fallback_and_exact_parity(monkeypatch):
    q = [0.1, 0.3, 0.7]
    vectors = np.random.default_rng(12).random((2050, 3))
    exact, mode = similarities(q, vectors)
    assert mode == "local"
    monkeypatch.setenv("ASSETS_SEARCH_KEY", secrets.token_hex(32))
    with worker() as a, worker() as b:
        assert httpx.post(a + "/score", content=b"x", trust_env=False).status_code == 403
        monkeypatch.setenv("ASSETS_SEARCH_WORKERS", a + "," + b)
        with ThreadPoolExecutor(max_workers=3) as clients:
            for values, mode in clients.map(lambda _: similarities(q, vectors), range(3)):
                np.testing.assert_allclose(values, exact, rtol=1e-6)
                assert mode == "distributed"
        monkeypatch.setenv("ASSETS_SEARCH_KEY", secrets.token_hex(32))
        values, mode = similarities(q, vectors)
        np.testing.assert_allclose(values, exact, rtol=1e-6)
        assert mode == "local-fallback"
    monkeypatch.setenv("ASSETS_SEARCH_WORKERS", "http://untrusted.invalid")
    with pytest.raises(ValueError, match="HTTPS"):
        similarities(q, vectors)


def test_source_lookup_identical_bytes_and_tiny_crop():
    exact = row("expected", "red")
    exact["source"] = "Archived frame 27"
    similar = row("other", "#ee1111")
    results = rank(
        {"intent": "source", "reference": {"regionNormalized": [0, 0, 0.001, 0.001]}},
        [similar, exact],
        exact["load"](),
    )
    assert results[0]["source"] == "Archived frame 27"
    assert results[0]["signals"]["sameBytes"] == 1


def test_500_candidates_with_picture_uses_at_most_five_originals():
    first = row("x")
    reads = []

    def loader():
        reads.append(1)
        return first["load"]()

    rows = [{**first, "renditionId": f"m{i}", "load": loader} for i in range(500)]
    result = rank({"limit": 20}, rows, first["load"]())
    assert len(result) == 20 and len(reads) == 5
    assert all(r["nearDuplicateOf"] == result[0]["renditionId"] for r in result[1:])
