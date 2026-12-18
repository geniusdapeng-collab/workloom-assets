"""Live event reads plus deterministic fault injection around the delivery checkpoint."""

import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest
from test_platform import product, release, target

from assets.client import Client
from assets.core import Problem, bootstrap, digest, now, uid
from assets.feed import MAX_ID, pull


@contextmanager
def client_for(api):
    client = Client(str(api.http.base_url), api.token)
    try:
        yield client
    finally:
        client.http.close()


def make_asset(api):
    return api.call("assets", dict(kind="scene", name="天文台", content={"truth": "fiction"}))[
        "assetId"
    ]


def disable(api, asset):
    return api.call("assets/" + asset + "/disable", {"reason": "停止使用"})


def test_staff_feed_tracks_manual_and_automatic_revocation_but_never_authorizes(api, tmp_path):
    staff = api.user("rights")
    consumer = api.user("consumer", consumer="shop")
    rev = release(api.user("reviewer"), product(api))
    grant = dict(consumer="shop", purpose="preview", targetId=rev["revisionId"], until=now(300))
    first = api.call("grants", grant)
    active = api.call("grants", grant)
    resolved = consumer.call("resolve", target(rev))
    bundle = consumer.call("packages", {"resolveId": resolved["resolveId"]})
    auth = dict(manifestHash=bundle["manifestHash"], useId="poster", actionHash=digest("poster"))
    decision = consumer.call("packages/" + bundle["packageId"] + "/authorize", auth)
    path = decision["files"][0]["path"]
    assert consumer.request("GET", path).is_success
    with client_for(staff) as client:
        partial = pull(client, tmp_path, limit=1, pages=1)
        assert partial["added"] == 1 and not partial["caughtUp"]
        initial = pull(client, tmp_path, limit=3)
        assert initial["caughtUp"] and not initial["notices"]
        staff.call("grants/" + first["grantId"] + "/revoke", {"reason": "暂停"})
        staff.call("revisions/" + rev["revisionId"] + "/withdraw", {"reason": "撤回"})
        # No new pull has occurred. Live authorization must already reject this file.
        consumer.call(path, code=403)
        disable(staff, rev["assetId"])
        result = pull(client, tmp_path, limit=2)
        assert result["cursor"] == staff.call("events")["nextCursor"]
        assert [(n["kind"], n["target"]) for n in result["notices"]] == [
            ("grant.revoked", first["grantId"]),
            ("grant.revoked", active["grantId"]),
            ("revision.withdrawn", rev["revisionId"]),
            ("asset.disabled", rev["assetId"]),
        ]
        replay = pull(client, tmp_path, from_cursor=0)
        assert (
            replay["cursor"] == result["cursor"] and not replay["notices"] and not replay["added"]
        )
        with pytest.raises(Problem):
            pull(client, tmp_path, from_cursor=result["cursor"] + 1)


def test_offline_resume_atomic_sink_and_concurrent_receivers(api, tmp_path, monkeypatch):
    asset = make_asset(api)
    with client_for(api) as client:
        before = pull(client, tmp_path)
        disable(api, asset)
        first = api.call("events?cursor=" + str(before["cursor"]))["nextCursor"]
        second = make_asset(api)
        disable(api, second)
        get = client.http.get
        calls = []

        def disconnect(path, *, params):
            calls.append(params["cursor"])
            if len(calls) == 2:
                raise httpx.ReadTimeout("断线")
            return get(path, params=params)

        monkeypatch.setattr(client.http, "get", disconnect)
        with pytest.raises(httpx.ReadTimeout):
            pull(client, tmp_path, limit=1)
        assert calls == [before["cursor"], first]

    def broken_pipe(result):
        assert result["added"] == 2
        assert [x["target"] for x in result["notices"]] == [asset, second]
        raise BrokenPipeError

    with client_for(api) as client:
        with pytest.raises(BrokenPipeError):
            pull(client, tmp_path, emit=broken_pipe)

    def resume(_):
        with client_for(api) as client:
            return pull(client, tmp_path)

    with ThreadPoolExecutor(3) as pool:
        runs = list(pool.map(resume, range(3)))
    assert all(not r["added"] and r["caughtUp"] for r in runs)
    assert [n["target"] for r in runs for n in r["notices"]] == [asset, second]


def test_reordering_duplicates_repair_and_invalid_pages(api, tmp_path, monkeypatch):
    first, second = make_asset(api), make_asset(api)
    disable(api, first)
    disable(api, second)
    events = api.call("events")["items"]
    a, b, x, y = events
    with client_for(api) as client, monkeypatch.context() as mp:
        page = {"items": [y, b, a, y], "nextCursor": y["eventId"]}
        mp.setattr(client.http, "get", lambda *args, **kwargs: httpx.Response(200, json=page))
        high = pull(client, tmp_path, pages=1)
        assert high["added"] == 3 and [n["target"] for n in high["notices"]] == [second]
        page.update(items=[b, a], nextCursor=b["eventId"])
        late = pull(client, tmp_path)
        assert late["cursor"] == y["eventId"] and not late["caughtUp"] and not late["notices"]
        page.update(items=[x, dict(y, target=first)], nextCursor=y["eventId"])
        with pytest.raises(Problem) as conflict:
            pull(client, tmp_path)
        assert conflict.value.code == "EVENT_CONFLICT"
        page.update(items=[x], nextCursor=MAX_ID)
        with pytest.raises(Problem) as malformed:
            pull(client, tmp_path)
        assert malformed.value.code == "FEED_CURSOR"
        for event in (True, 0, MAX_ID + 1, 2.5):
            page.update(items=[dict(x, eventId=event)], nextCursor=event)
            with pytest.raises(Problem):
                pull(client, tmp_path)
        mp.setattr(client.http, "get", lambda *args, **kw: httpx.Response(503))
        with pytest.raises(Problem) as offline:
            pull(client, tmp_path)
        assert offline.value.status == 503
    with client_for(api) as client:
        partial = pull(client, tmp_path, pages=1, limit=1, from_cursor=0)
        assert partial["cursor"] == high["cursor"] and partial["scanCursor"] == a["eventId"]
        recovered = pull(client, tmp_path, from_cursor=partial["scanCursor"])
        assert recovered["added"] == 1 and recovered["cursor"] == high["cursor"]
        assert [n["target"] for n in recovered["notices"]] == [first]


def test_namespaces_permissions_and_private_paths(api, platform, tmp_path):
    for role in ("consumer", "partner"):
        outsider = api.user(role)
        outsider.call("events", code=403)
        with client_for(outsider) as client, pytest.raises(Problem) as error:
            pull(client, tmp_path)
        assert error.value.status == 403
    assert not list(tmp_path.iterdir())
    actor = api.user("editor")
    disable(api, make_asset(api))
    with client_for(api) as client:
        initial = pull(client, tmp_path)
        assert len(initial["notices"]) == 1
        bad = tmp_path / "public"
        bad.mkdir()
        bad.chmod(0o755)
        with pytest.raises(Problem):
            pull(client, bad)
    with client_for(actor) as editor:
        fresh = pull(editor, tmp_path)
        assert fresh["stream"] != initial["stream"] and len(fresh["notices"]) == 1
        name = actor.call("me")["actor"]
        api.call("identities/" + name + "/disable", {"reason": "expired"})
        with pytest.raises(Problem) as blocked:
            pull(editor, tmp_path)
        assert blocked.value.status == 401
    with client_for(api) as client:
        notice = pull(client, tmp_path)["notices"][0]
        assert notice["kind"] == "identity.disabled" and notice["target"] == name
    for tenant, workspace in (("tenant", uid("workspace")), ("other", api.call("me")["workspace"])):
        token = secrets.token_hex(32)
        bootstrap(platform[0], tenant, workspace, "admin", token)
        with client_for(type(api)(api.http, token)) as client:
            result = pull(client, tmp_path)
            assert result["stream"] != initial["stream"]
            assert result["cursor"] == 0 and result["caughtUp"] and not result["notices"]


def test_single_run_cli_and_denial_without_token_leak(api, tmp_path):
    reviewer = api.user("reviewer")
    outsider = api.user("partner")
    asset = make_asset(api)
    disable(api, asset)

    def run(user, code):
        env = {**os.environ, "ASSETS_URL": str(api.http.base_url), "ASSETS_TOKEN": user.token}
        result = subprocess.run(
            [sys.executable, "-m", "assets.feed", "--directory", tmp_path],
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode == code
        assert user.token not in result.stdout + result.stderr
        return json.loads(result.stderr if code else result.stdout)

    assert run(reviewer, 0)["notices"][0]["target"] == asset
    assert not run(reviewer, 0)["notices"]
    assert run(outsider, 1)["error"] == "FORBIDDEN"


def test_notification_overflow_and_page_limits(api, tmp_path):
    expected = []
    for _ in range(101):
        asset = make_asset(api)
        disable(api, asset)
        expected.append(asset)
    with client_for(api) as client:
        for limit, pages in [(0, 1), (101, 1), (1, 0), (1, 1001), (True, 1)]:
            with pytest.raises(Problem):
                pull(client, tmp_path, limit=limit, pages=pages)
        first = pull(client, tmp_path, limit=100)
        assert first["caughtUp"] and first["moreNotices"]
        assert first["added"] == 202
        assert [n["target"] for n in first["notices"]] == expected[:100]
        second = pull(client, tmp_path)
        assert second["cursor"] == first["cursor"] and not second["added"]
        assert not second["moreNotices"]
        assert [n["target"] for n in second["notices"]] == expected[100:]
