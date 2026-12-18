"""Recovery drill in separate socket-only clusters with ephemeral credentials."""

import json
import secrets

import psycopg
import pytest
from psycopg.rows import dict_row

from assets import access, agents, catalog, jobs, media, studio, supply, worker
from assets.core import Problem, Store, bootstrap, digest, identify, now
from assets.local import cluster
from tools import backup


def prepared(tmp_path, monkeypatch):
    home = tmp_path / "source"
    home.mkdir(mode=0o700)
    token = secrets.token_hex(32)
    backup.write(home / "admin.key", token.encode())
    backup.write(home / "signing.key", secrets.token_hex(32).encode())
    monkeypatch.setenv("ASSETS_HOME", str(home))
    monkeypatch.setenv("ASSETS_SIGNING_KEY", (home / "signing.key").read_text())
    monkeypatch.setenv("ASSETS_COSTS", '{"scene":5}')
    monkeypatch.delenv("ASSETS_OLLAMA_MODEL", raising=False)
    return home, token


def scene(store):
    picture = studio.run("scene", {"views": ["front"], "width": 160, "height": 128}, [])[0]
    image = media.store_media(
        store, picture["data"], picture["mime"], "generated", "front", "test", picture["meta"]
    )
    return catalog.create(
        store,
        {
            "name": "云岭 / 门廊\n夜景",
            "kind": "scene",
            "content": {
                "truth": "fiction",
                "media": [{"renditionId": image["renditionId"], "role": "front"}],
            },
        },
    )


def sign(store, asset):
    plan = {"draftId": asset["draftId"], "hash": asset["hash"], "purposes": ["preview"]}
    review = catalog.review(
        store,
        {
            **plan,
            "checks": ["facts", "media", "consistency"],
            "note": "checked",
            "decision": "approve",
        },
    )
    rev = catalog.release(
        store, {**plan, "reviewId": review["reviewId"], "previousRevisionId": None}
    )
    resolution = supply.resolve(
        store,
        {
            "purpose": "preview",
            "contextRef": "drill",
            "items": [{"key": "front", "assetId": asset["assetId"], "media": {"role": "front"}}],
        },
    )
    packet = supply.package(store, {"resolveId": resolution["resolveId"]})
    store.remember("old-transaction", digest(packet), packet)
    return rev


def submit(store, budget, seed):
    plan = agents.plan(
        store,
        {
            "brief": "制作虚构太空基地",
            "purpose": "preview",
            "outputs": [{"operation": "scene", "key": "a", "params": {"seed": seed}}],
        },
    )
    return jobs.submit(
        store,
        {"budgetRef": budget["budgetRef"], "planId": plan["planId"], "planHash": plan["planHash"]},
    )


def test_recover_older_drafts_against_latest_ledger_and_access(tmp_path, monkeypatch):
    home, token = prepared(tmp_path, monkeypatch)
    first, latest, dest = (tmp_path / name for name in ("first", "latest", "dest"))
    with cluster(home) as (owner, runtime):
        bootstrap(owner, "local", "main", "owner", token)
        bootstrap(owner, "other", "main", "owner", secrets.token_hex(32))
        with psycopg.connect(runtime, row_factory=dict_row) as c:
            store = Store(c, identify(c, token))
            asset = scene(store)
            other = scene(store)
            rev = sign(store, asset)
            grant = access.grant(
                store,
                {
                    "targetId": rev["revisionId"],
                    "consumer": "shop",
                    "purpose": "preview",
                    "until": now(3600),
                },
            )
            current = access.grant(
                store,
                {
                    "targetId": rev["revisionId"],
                    "consumer": "edit",
                    "purpose": "preview",
                    "until": now(3600),
                },
            )
            budget = jobs.budget(
                store, {"label": "local unit test", "capMinor": 20, "currency": "CNY"}
            )
            store.event("test.before", asset["assetId"])
        with pytest.raises(backup.Invalid, match="停止"):
            backup.create(home, first)
    old = backup.create(home, first)
    assert old["objects"] == 1
    assert not list(first.rglob("*.key"))
    tables = backup.verify(first, old["snapshotId"])["tables"]
    assert tables["replay"]["rows"] == 1
    assert tables["visual_term"]["rows"] > 0
    with cluster(home) as (_, runtime), psycopg.connect(runtime, row_factory=dict_row) as c:
        store = Store(c, identify(c, token))
        access.revoke(store, {"reason": "latest revocation"}, grant["grantId"])
        catalog.disable(store, {"reason": "no further use"}, other["assetId"])
        asset = store.find("asset", asset["assetId"])
        catalog.patch(store, {"name": "later changes"}, asset["draftId"], asset["etag"])
        done = submit(store, budget, 1)
        job, step = worker.claim(store)
        worker.finish(
            store,
            job,
            step,
            (
                studio.run(
                    "scene", {"views": ["front"], "seed": 1, "width": 160, "height": 128}, []
                ),
                {},
            ),
        )
        running = submit(store, budget, 2)
        worker.claim(store)
        queued = submit(store, budget, 3)
        store.event("test.latest", asset["assetId"])
    meta = backup.create(home, latest)
    assert meta["ledger"]["CNY"] == {"spentMinor": 5, "reservedMinor": 10}
    assert meta["unsettledSteps"] == 2
    with pytest.raises(backup.Invalid, match="顺序"):
        backup.restore(first, old["snapshotId"], dest, (latest, meta["snapshotId"]))
    restored = backup.restore(latest, meta["snapshotId"], dest, (first, old["snapshotId"]))
    assert restored["drafts"] == 1 and restored["ledger"] == meta["ledger"]
    assert len(json.loads((dest / "recovery.json").read_bytes())["spaces"]) == 2
    monkeypatch.setenv("ASSETS_HOME", str(dest))
    with cluster(dest) as (_, runtime), psycopg.connect(runtime, row_factory=dict_row) as c:
        with pytest.raises(Problem) as exc:
            identify(c, token)
        assert exc.value.code == "UNAUTHENTICATED"
        admin = Store(c, identify(c, (dest / "admin.key").read_text()))
        draft = admin.find("asset", asset["assetId"])
        assert draft["status"] == "draft" and draft["name"] == asset["name"]
        assert draft["draftId"] != asset["draftId"] and not draft.get("reviewId")
        assert draft["revisionId"] == rev["revisionId"]
        assert admin.find("asset", other["assetId"])["status"] == "disabled"
        assert admin.find("grant", grant["grantId"])["reason"] == "latest revocation"
        assert admin.find("grant", current["grantId"])["status"] == "revoked"
        assert admin.find("job", done["jobId"])["status"] == "completed"
        for j in (queued, running):
            recovered = admin.find("job", j["jobId"])
            assert recovered["status"] == "unknown" and recovered["steps"][0]["status"] == "unknown"
            with pytest.raises(Problem):
                jobs.retry(admin, {"reason": "do not resubmit"}, j["jobId"])
        assert not worker.claim(admin)
        assert admin.find("budget", budget["budgetRef"])["reservedMinor"] == 10
        record = admin.find("media", rev["content"]["media"][0]["renditionId"])
        assert digest(media.read(admin, record)) == record["sha256"]
        assert (
            c.execute("SELECT count(*) AS n FROM visual_term").fetchone()["n"]
            >= tables["visual_term"]["rows"]
        )
        # Resolve one held reservation. The old job must never be claimed again.
        jobs.reconcile(
            admin,
            {"key": "a", "actualMinor": 2, "outcome": "accounted", "evidence": "test receipt"},
            running["jobId"],
        )
        assert not worker.claim(admin)
        assert admin.find("budget", budget["budgetRef"])["reservedMinor"] == 5
        assert admin.find("budget", budget["budgetRef"])["spentMinor"] == 7
        admin.event("test.sequence", asset["assetId"])
    # A second recovery generation can verify packages signed before rotation.
    followup = backup.create(dest, tmp_path / "recovered-again")
    assert followup["ledger"]["CNY"] == {"spentMinor": 7, "reservedMinor": 5}


def test_integrity_and_no_overwrite(tmp_path, monkeypatch):
    home, token = prepared(tmp_path, monkeypatch)
    monkeypatch.setenv("ASSETS_PGVECTOR", "off")
    folder = tmp_path / "backup"
    with cluster(home) as (owner, runtime), psycopg.connect(runtime, row_factory=dict_row) as c:
        bootstrap(owner, "local", "main", "owner", token)
        scene(Store(c, identify(c, token)))
    receipt = backup.create(home, folder)["snapshotId"]
    with pytest.raises(backup.Invalid, match="回执"):
        backup.verify(folder, "0" * 64)
    with pytest.raises(backup.Invalid, match="覆盖"):
        backup.restore(folder, receipt, home)
    with pytest.raises(backup.Invalid, match="之外"):
        backup.restore(folder, receipt, folder / "nested")
    assert backup.restore(folder, receipt, tmp_path / "clean")["drafts"] == 0
    files = [
        folder / "manifest.json",
        folder / "entity.copy",
        folder / "objects.ndjson",
        next((folder / "objects").glob("*/*/*")),
    ]
    for path in files:
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([255 - data[-1]]))
        with pytest.raises(backup.Invalid):
            backup.restore(folder, receipt, tmp_path / "poison")
        assert not (tmp_path / "poison").exists()
        path.write_bytes(data)
    blob = files[-1]
    blob.rename(tmp_path / "detached")
    blob.symlink_to(tmp_path / "detached")
    with pytest.raises(backup.Invalid):
        backup.verify(folder, receipt)


def test_reject_broken_ledger_and_unsafe_source(tmp_path, monkeypatch):
    home, token = prepared(tmp_path, monkeypatch)
    with cluster(home) as (owner, runtime), psycopg.connect(runtime, row_factory=dict_row) as c:
        bootstrap(owner, "local", "main", "owner", token)
        store = Store(c, identify(c, token))
        budget = jobs.budget(store, {"label": "test", "capMinor": 20, "currency": "CNY"})
        budget["spentMinor"] = 7
        store.save("budget", budget["budgetRef"], budget)
    with pytest.raises(backup.Invalid, match="账本总额"):
        backup.create(home, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
    home.chmod(0o750)
    with pytest.raises(backup.Invalid, match="私有目录"):
        backup.create(home, tmp_path / "bad")


def test_refuse_untracked_tables_and_missing_text_index(tmp_path, monkeypatch):
    home, token = prepared(tmp_path, monkeypatch)
    folder = tmp_path / "bad"
    with cluster(home) as (owner, runtime):
        bootstrap(owner, "local", "main", "owner", token)
        with psycopg.connect(runtime, row_factory=dict_row) as c:
            scene(Store(c, identify(c, token)))
        with psycopg.connect(owner) as c:
            assert c.execute("DELETE FROM visual_term").rowcount > 0
    with pytest.raises(backup.Invalid, match="关键词索引"):
        backup.create(home, folder)
    assert not folder.exists()
    with cluster(home) as (owner, _), psycopg.connect(owner) as c:
        c.execute("CREATE TABLE future_data(id text)")
    with pytest.raises(backup.Invalid, match="表结构"):
        backup.create(home, folder)
    assert not folder.exists()
