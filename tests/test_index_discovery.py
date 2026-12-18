"""Exercise portable and native PostgreSQL storage with the same visibility tests."""

import io

import psycopg
import pytest
from PIL import Image
from psycopg.rows import dict_row

from assets.core import Problem, Store
from assets.discovery import extract, index
from assets.local import cluster


def _image(color):
    out = io.BytesIO()
    Image.new("RGB", (240, 160), color).save(out, format="PNG")
    return out.getvalue()


def _insert(s, rid, color, name, label=""):
    data = _image(color)
    analysis = extract(data, "image/png", ocr=False)
    analysis["text"] = label
    m = {"mime": "image/png", "renditionId": rid, "analysis": analysis, "metadata": {"name": name}}
    s.add("media", rid, m)
    index.add(s, m)


def _store(conn, tenant="A", workspace="one", role="admin"):
    return Store(conn, {"tenant": tenant, "workspace": workspace, "actor": "user", "role": role})


@pytest.mark.parametrize("mode", ["off", "auto"])
def test_index_visibility_reindex_and_rollback(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("ASSETS_PGVECTOR", mode)
    monkeypatch.setenv("ASSETS_SEARCH_ANN", "on")
    monkeypatch.delenv("ASSETS_RETRIEVAL_MODEL", raising=False)
    with cluster(tmp_path / "demo") as (owner, runtime):
        with psycopg.connect(owner) as c:
            index.migrate(c, "assets_app")
            has_vector = bool(
                c.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone()
            )
        with psycopg.connect(runtime, row_factory=dict_row) as c:
            s = _store(c)
            assert index.status(s)["storage"] == ("pgvector" if has_vector else "bytea")
            assert not index.nearest(s, None, "不存在", None)
            _insert(s, "a", "blue", "田园采收", "铭牌 350mL")
            _insert(s, "b", "red", "科幻飞船", "A320")
            assert index.nearest(s, None, "乡村", None) == ["a"]
            assert index.nearest(s, None, "A320", None) == ["b"]
            assert index.nearest(s, _image("red"), "", [0, 0, 0.5, 0.5], 1) == ["b"]
            assert index.nearest(s, _image("red"), "", None) == ["b", "a"]
            assert index.nearest(s, _image("red"), "采收", None) == ["b", "a"]
            built = index.manage(s, {"action": "build", "target": index.DETAIL, "limit": 1})
            assert not built["complete"] and built["inserted"] == 1
            activate = {"action": "activate", "target": index.DETAIL, "epoch": 1}
            with pytest.raises(Problem) as p:
                index.manage(s, activate)
            assert p.value.code == "INCOMPLETE_INDEX"
            assert index.status(s)["active"] == index.BALANCED
            _insert(s, "c", "yellow", "节庆")
            finished = index.manage(s, {"action": "build", "target": index.DETAIL})
            assert finished["complete"] and finished["inserted"] == 1
            assert index.nearest(s, None, "庆典", None, generation=index.DETAIL) == ["c"]
            active = index.manage(s, activate)
            assert active["active"] == index.DETAIL and active["previous"] == index.BALANCED
            with pytest.raises(Problem) as p:
                index.manage(s, {"action": "rollback", "epoch": 1})
            assert p.value.code == "STALE_INDEX"
            _insert(s, "d", "green", "乡村")
            rolled = index.manage(s, {"action": "rollback", "epoch": 2})
            assert rolled["active"] == index.BALANCED and rolled["epoch"] == 3
            assert rolled["counts"] == {index.BALANCED: 4, index.DETAIL: 4}
            assert index.nearest(s, _image("green"), "", None, limit=1) == ["d"]
            c.commit()
            for tenant, workspace in [("A", "two"), ("B", "one")]:
                other = _store(c, tenant, workspace)
                assert index.status(other)["counts"] == {}
                assert not index.nearest(other, _image("red"), "飞船", None)
                _insert(other, "b", "purple", "雪山")
                assert index.nearest(other, None, "雪山", None) == ["b"]
                c.commit()
            s = _store(c)
            assert not index.nearest(s, None, "雪山", None)
            with pytest.raises(Problem) as p:
                index.nearest(_store(c, role="consumer"), None, "科幻", None)
            assert p.value.status == 403
            with pytest.raises(Problem) as p:
                index.manage(_store(c, role="editor"), activate)
            assert p.value.status == 403


def test_http_index_lifecycle_and_filename_deduplication(api):
    import base64

    from assets.core import digest

    picture = _image("green")
    ticket = api.call(
        "uploads",
        dict(
            mime="image/png",
            name="稻田收割.png",
            origin="photo",
            bytes=len(picture),
            sha256=digest(picture),
        ),
    )
    original = api.call(
        "uploads/" + ticket["uploadId"] + "/complete",
        dict(base64=base64.b64encode(picture).decode()),
    )
    asset = api.call(
        "assets",
        dict(
            kind="scene",
            name="池塘",
            content={
                "truth": "verified",
                "media": [{"role": "front", "renditionId": original["renditionId"]}],
            },
        ),
    )
    query = dict(purpose="preview", scope="workspace", text="丰收")
    rows = api.call("search", query)["eligible"]
    assert len(rows) == 1 and rows[0]["assetId"] == asset["assetId"]
    assert rows[0]["ranks"]["semantic"] == 1
    consumer = api.user("consumer")
    consumer.call("search", query, 403)
    consumer.call("index", code=403)
    assert not consumer.call("search", {"purpose": "preview", "text": "丰收"})["eligible"]
    result = api.call("index", {"action": "build", "target": "detail-v1"})
    assert result["complete"] and result["inserted"] == 1
    newer = api.call(
        "index", {"action": "activate", "target": "detail-v1", "epoch": result["epoch"]}
    )
    assert newer["active"] == "detail-v1"
    assert (
        api.call("index", {"action": "rollback", "epoch": newer["epoch"]})["active"]
        == "balanced-v1"
    )


def test_authorized_search_checks_collection_members(api):
    from test_platform import image, release, upload

    from assets.core import now

    owner = release(
        api, api.call("assets", dict(kind="scene", name="林地", content=dict(truth="fiction")))
    )
    photo = upload(api, image("green"))
    collection = release(
        api,
        api.call(
            "assets",
            dict(
                kind="collection",
                name="自然风物",
                content=dict(
                    truth="fiction",
                    members=[dict(role="scene", revisionId=owner["revisionId"])],
                    media=[dict(role="cover", renditionId=photo["renditionId"])],
                ),
            ),
        ),
    )
    consumer = api.user("consumer", consumer="gallery")
    query = {"purpose": "preview", "text": "自然风物"}
    grant = dict(consumer="gallery", purpose="preview", until=now(60))
    api.call("grants", dict(targetId=collection["revisionId"], **grant))
    assert not consumer.call("search", query)["eligible"]
    api.call("grants", dict(targetId=owner["revisionId"], **grant))
    (hit,) = consumer.call("search", query)["eligible"]
    assert hit["revisionId"] == collection["revisionId"]
    api.call("assets/" + owner["assetId"] + "/disable", dict(reason="停用"))
    assert not consumer.call("search", query)["eligible"]
    assert not api.call("search", query)["eligible"]
