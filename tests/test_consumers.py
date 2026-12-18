import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_platform import image, product, release, target, upload

from assets.client import Client
from assets.consumers import EditSource, catalog_page
from assets.core import Problem, digest, now


def http(api):
    return Client(str(api.http.base_url), api.token, api.call("me")["publicKey"])


def test_edit_and_independent_catalog(api, tmp_path):
    purposes = ["edit.reference", "catalog.internal-preview"]
    reviewer = api.user("reviewer", purposes)
    r = release(reviewer, product(api), purposes)
    callers = [
        api.user("consumer", [p], consumer=n)
        for p, n in zip(purposes, ["edit", "shop"], strict=True)
    ]
    for user, p in zip(callers, purposes, strict=True):
        me = user.call("me")
        api.call(
            "grants",
            dict(
                consumer=me["consumer"],
                actor=me["actor"],
                purpose=p,
                contextRef="project",
                until=now(3600),
                targetId=r["revisionId"],
            ),
        )
    edit = EditSource(http(callers[0]), tmp_path, "project")
    body = target(r)["items"]
    receipt = edit.shot("03", body, "local-layered", {"frame": "03"})
    assert receipt["bindings"][0]["sha256"] == digest(image("#efece1"))
    assert (
        edit.shot("03", body, "local-layered", {"frame": "03"})["packageId"] == receipt["packageId"]
    )
    with pytest.raises(Problem, match="新制作轮次"):
        edit.shot("03", [dict(body[0], packId="C")], "local-layered", {})
    result, usage = catalog_page(http(callers[1]), "project", body[0], "page1")
    assert "350 mL" in result and receipt["items"][0]["revisionId"] in result
    assert usage["usageId"]
    assert receipt["items"][0]["revisionId"] == r["revisionId"]
    with pytest.raises(Problem):
        catalog_page(http(callers[0]), "project", body[0], "x")
    legacy = {"03": {"hashes": [digest(image("#efece1"))], "order": "historical"}}
    assert (
        EditSource(None, tmp_path, "legacy", "legacy", legacy, "test").shot("03", [], None, None)
        == legacy["03"]
    )
    shadow = EditSource(http(callers[0]), tmp_path, "comparison", "shadow", legacy)
    assert not shadow.shot("03", body, "local-layered", {})["sameBytes"]
    with pytest.raises(Problem):
        EditSource(http(callers[0]), tmp_path, "project", "shadow", legacy)


def test_three_subject_order_and_boundaries(api, tmp_path):
    edit = EditSource(http(api), tmp_path, "movie")
    items = []
    for kind, color in (("character", "red"), ("product", "green"), ("scene", "blue")):
        m = upload(api, image(color))
        a = api.call(
            "assets",
            dict(
                kind=kind,
                name=kind,
                content=dict(
                    truth="fiction", media=[dict(role="front", renditionId=m["renditionId"])]
                ),
            ),
        )
        r = release(api, a, ["edit.reference"])
        items.append(
            dict(
                kind=kind,
                key=kind,
                assetId=r["assetId"],
                revisionId=r["revisionId"],
                media=dict(role="front"),
            )
        )
    with pytest.raises(Problem) as issue:
        edit.shot("s1", items, "edit-character-background", {})
    assert issue.value.issues["gaps"][0]["code"] == "INPUT_COMBINATION_UNSUPPORTED"
    bound = edit.shot("s1", items, "local-layered", {"operation": "poster"})["bindings"]
    assert [x["kind"] for x in bound] == ["character", "product", "scene"]
    for n, outcome in ((2, "blocked"), (3, "ready"), (4, "ready")):
        req = dict(
            purpose="edit.reference",
            contextRef="movie",
            items=items,
            capabilities=dict(maxInputs=n, multiSubject=True),
        )
        assert api.call("resolve", req)["status"] == outcome


def test_cli_mcp_roundtrip(api):
    r = release(api.user("reviewer"), product(api))
    b = target(r)
    native = api.call("resolve", b)
    env = {**os.environ, "ASSETS_URL": str(api.http.base_url), "ASSETS_TOKEN": api.token}

    def execute(name, data):
        result = subprocess.run(
            [sys.executable, "-m", "assets." + name]
            + (["resolve", "--json", "-"] if name == "cli" else []),
            env=env,
            text=True,
            input=data,
            check=True,
            capture_output=True,
            timeout=20,
        )
        assert api.token not in result.stderr + result.stdout
        return [json.loads(x) for x in result.stdout.splitlines()]

    batch = execute("cli", json.dumps(b))[0]
    assert batch["items"] == native["items"]
    requests = [
        ("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}),
        ("tools/list", {}),
        ("tools/call", {"name": "resolve_assets", "arguments": b}),
    ]
    lines = [dict(id=i, method=m, params=p, jsonrpc="2.0") for i, (m, p) in enumerate(requests)]
    lines.insert(1, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    result = execute("mcp", "".join(json.dumps(x) + "\n" for x in lines))
    assert result[1]["result"]["tools"]
    item = result[2]["result"]["structuredContent"]["items"][0]
    assert item["revisionId"] == r["revisionId"] and item["claims"][0]["value"] == 350
    assert item["candidates"][0]["sha256"] == native["items"][0]["candidates"][0]["sha256"]
    assert "locator" not in item["claims"][0]


def test_legacy_supplement_and_response(api):
    mapping = dict(
        instance="edit-local",
        legacyKind="look",
        legacyId="1",
        legacyVersion="2026",
        profile=dict(kind="character", name="角色", fields=dict(lookId="abc")),
    )
    first = api.call("legacy", mapping)
    assert api.call("legacy", mapping) == first
    mapping["profile"]["name"] = "changed"
    api.call("legacy", mapping, 409)
    app = api.user("consumer")
    data = dict(contextRef="project", assetId=first["assetId"], purpose="preview", note="需背面")
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda _: app.call("supplements", data), range(3)))
    assert len({r["supplementId"] for r in results}) == 1
    api.call("supplements/" + results[0]["supplementId"] + "/reply", dict(note="请提供原片"))
    assert app.call("supplements")["items"][0]["responses"][0]["note"] == "请提供原片"
    assert not api.user("consumer").call("supplements")["items"]


def test_require_stable_mcp_keys_and_valid_id_before_writes(api):
    from assets.mcp import handle

    client = http(api)
    args = dict(assetId="a", contextRef="project", purpose="preview", note="request", key="same")
    params = {"name": "request_supplement", "arguments": args}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    for key in ("", None, False, 1, ["key"], "x" * 151, "test\n"):
        request = dict(message, params=dict(params, arguments=dict(args, key=key)))
        assert handle(client, json.dumps(request))["error"]["code"] == -32602
    for identifier in (None, True, [], {}):
        assert handle(client, json.dumps(dict(message, id=identifier)))["error"]["code"] == -32600
    assert not api.call("supplements")["items"]
    assert not handle(client, json.dumps(message))["result"]["isError"]
    assert len(api.call("supplements")["items"]) == 1


def test_client_context_and_decision_must_match_before_download(api, monkeypatch):
    client = http(api)
    row = release(api.user("reviewer"), product(api))
    resolved = client.call("resolve", target(row))
    package = client.call("packages", {"resolveId": resolved["resolveId"]})
    with pytest.raises(Problem, match="项目"):
        client.fetch(package, "use", {}, None, context={"contextRef": "other"})
    with pytest.raises(Problem, match="清单"):
        client.fetch(dict(package, keyId="1" * 64), "use", {}, None)
    real = client.call
    changes = {}

    def changed(path, *args, **kwargs):
        assert not kwargs.get("binary")
        record = real(path, *args, **kwargs)
        return {**record, **changes} if path.endswith("/authorize") else record

    monkeypatch.setattr(client, "call", changed)
    for changes in ({"expiresAt": now(-60)}, {"actionHash": digest("wrong")}, {"files": []}):
        with pytest.raises(Problem, match="授权"):
            client.fetch(package, "use", {}, None)


def test_private_cache_files_and_concurrent_writers(tmp_path):
    from assets.client import cache_file, private_directory

    target_dir = tmp_path / "cache"
    target_dir.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(target_dir)
    with pytest.raises(Problem, match="私有"):
        private_directory(link)
    target_dir.chmod(0o755)
    with pytest.raises(Problem, match="私有"):
        private_directory(target_dir)
    target_dir.chmod(0o700)
    data = image("green")
    sha = digest(data)
    with ThreadPoolExecutor(6) as pool:
        paths = list(pool.map(lambda _: cache_file(target_dir, sha, data), range(12)))
    assert len(set(paths)) == 1 and paths[0].read_bytes() == data
    assert not paths[0].stat().st_mode & 0o077
    paths[0].rename(tmp_path / "outside")
    paths[0].symlink_to(tmp_path / "outside")
    with pytest.raises(Problem, match="缓存"):
        cache_file(target_dir, sha, data)


def test_legacy_snapshot_is_frozen_and_empty_shadow_is_not_match(api, tmp_path):
    original = {"01": {"hashes": []}}
    reader = EditSource(None, tmp_path, "old", "legacy", original, "history")
    original["01"]["hashes"].append("changed")
    reader.shot("01", [], None, None)["hashes"].append("changed")
    assert reader.shot("01", [], None, None)["hashes"] == []
    source = EditSource(http(api), tmp_path, " movie ", "shadow", {"01": {"hashes": []}})
    result = source.shot("01", [{"key": "a", "assetId": "missing"}], "local-layered", {})
    assert not result["sameBytes"]
    with pytest.raises(Problem, match="来源"):
        EditSource(http(api), tmp_path, "movie")
    new = EditSource(http(api), tmp_path, "new")
    for value in (None, 0, True, "1", 1.5):
        with pytest.raises(Problem):
            new.shot("01", [], "local-layered", {}, value)
