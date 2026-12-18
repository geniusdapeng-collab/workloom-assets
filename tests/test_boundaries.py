"""Access, job and fact boundaries exercised over real HTTP and PostgreSQL."""

import secrets
from concurrent.futures import ThreadPoolExecutor

from test_platform import image, product, release, run, submit, target, upload

from assets import supply, worker
from assets.core import digest, now
from assets.server import app


def test_fact_expiry_blocks_original_resolve_package_decision_and_download(api, monkeypatch):
    asset = product(api)
    expiry = now(3600)
    asset["content"]["claims"][0]["validUntil"] = expiry
    updated = api.call(
        "drafts/" + asset["draftId"], {"content": asset["content"]}, etag=asset["etag"]
    )
    rev = release(api.user("reviewer"), updated)
    req = target(rev)
    res = api.call("resolve", req, key="check")
    body = {"resolveId": res["resolveId"]}
    package = api.call("packages", body, key="sign")
    path = "packages/" + package["packageId"] + "/authorize"
    use = dict(actionHash=digest("edit"), useId="case", manifestHash=package["manifestHash"])
    decision = api.call(path, use, key="decide")
    future = supply.future
    monkeypatch.setattr(supply, "future", lambda dt: dt != expiry and future(dt))
    for endpoint, data, key in [
        ("resolve", req, "check"),
        ("packages", body, "sign"),
        (path, use, "decide"),
    ]:
        assert api.call(endpoint, data, 403, key=key)["code"] == "EXPIRED"
    api.call(decision["files"][0]["path"], code=403)
    current = api.call("resolve", req)
    assert current["status"] == "blocked" and not current["items"][0]["claims"]


def test_role_scope_and_partner_wildcard(api):
    rev = release(api.user("reviewer"), product(api))
    partner = api.user("partner")
    api.call(
        "identities",
        dict(
            role="partner",
            actor="*",
            purposes=["preview"],
            consumer="studio",
            token=secrets.token_hex(32),
        ),
        422,
    )
    partner.call(
        "requests",
        dict(contextRef=" * ", note="test", purpose="preview", revisionId=rev["revisionId"]),
        422,
    )
    req = dict(
        consumer="studio",
        actor=partner.call("me")["actor"],
        purpose="preview",
        until=now(180),
        fields=["capacity"],
        roles=["front"],
    )
    api.call("grants", dict(req, targetId=rev["content"]["media"][0]["renditionId"]), 404)
    grant = api.call("grants", dict(req, targetId=rev["revisionId"]))
    payload = target(rev)
    payload["items"][0].pop("assetId")
    assert partner.call("resolve", payload, key="scope")["status"] == "ready"
    api.call("grants/" + grant["grantId"] + "/revoke", dict(reason="rotate"))
    api.call("grants", dict(req, targetId=rev["revisionId"]))
    partner.call("resolve", payload, 403, key="scope")
    assert partner.call("resolve", payload)["status"] == "ready"
    payload["items"][0]["fields"] = ["unsupported"]
    partner.call("resolve", payload, 403)


def test_ambiguity_missing_optional_and_limit(api):
    reviewer = api.user("reviewer")
    a, b = [release(reviewer, product(api)) for _ in range(2)]
    req = dict(contextRef="project", purpose="preview", items=[dict(key="a", name="浅色壶")])
    assert api.call("resolve", req, 409)["code"] == "AMBIGUOUS"
    req["items"] = [
        dict(key="a", assetId=a["assetId"]),
        dict(key="b", assetId=b["assetId"], packId="old", required=False),
    ]
    res = api.call("resolve", req)
    pkg = api.call("packages", dict(resolveId=res["resolveId"]))
    assert res["status"] == "partial" and len(pkg["manifest"]["items"]) == 1
    req["items"] = [dict(key=str(i), assetId=a["assetId"]) for i in range(21)]
    api.call("resolve", req, 422)
    req["items"] = []
    api.call("resolve", req, 422)


def test_independent_jobs_and_cancellation(api, monkeypatch):
    monkeypatch.setenv("ASSETS_COSTS", '{"scene":10}')
    budget = api.call("budgets", dict(currency="CNY", capMinor=30, label="local"))
    editor = api.user()
    other = api.user()
    plan = editor.call(
        "plans",
        dict(
            purpose="preview",
            brief="space",
            outputs=[dict(key=k, operation="scene") for k in ["x", "y"]],
        ),
    )

    def launch(_):
        return editor.call(
            "jobs",
            dict(planId=plan["planId"], planHash=plan["planHash"], budgetRef=budget["budgetRef"]),
        )["jobId"]

    with ThreadPoolExecutor(4) as pool:
        ids = set(pool.map(launch, range(4)))
    assert len(ids) == 1
    path = "jobs/" + ids.pop()
    other.call(path + "/cancel", dict(reason="stop"), 403)
    me = editor.call("me")
    with app.state.pool.connection() as c:
        job, step = worker.claim(worker.worker(c, me["tenant"], me["workspace"]), "render")
    current = editor.call(path + "/cancel", dict(reason="cancel pending"))
    assert current["reservedMinor"] == 10
    with app.state.pool.connection() as c:
        worker.finish(
            worker.worker(c, me["tenant"], me["workspace"]), job, step, None, "LOCAL_FAILURE"
        )
    assert not run(api)
    assert api.call(path)["status"] == "cancelled"
    assert api.call("budgets")["items"][0]["reservedMinor"] == 0


def test_separate_queues_partial_delivery_and_receipts(api):
    plan = api.call(
        "plans", dict(purpose="preview", brief="寻找城市地标实拍，同时另做未来乡村三机位昼夜空镜")
    )
    capture, design, qa = plan["items"]
    assert capture["gaps"] and design["params"]["theme"] == "rural"
    assert qa["dependsOn"] == [design["key"]]
    job = api.call("jobs", dict(planId=plan["planId"], planHash=plan["planHash"]))
    me = api.call("me")

    def tick(queue):
        return worker.tick(app.state.pool, me["tenant"], me["workspace"], queue)

    assert not tick("qa") and not tick("search") and tick("render") and tick("qa")
    result = api.call("jobs/" + job["jobId"])
    assert result["status"] == "partial"
    assert [i["status"] for i in result["steps"]] == ["blocked", "completed", "completed"]
    assert len(result["steps"][1]["results"]) == 6
    assert api.call("receipts/" + result["steps"][2]["receiptId"])["hashes"]


def test_generated_reupload_is_usable_but_does_not_prove_photography(api):
    job = submit(api, [dict(key="g", operation="pose", params=dict(width=160, height=160))])
    assert run(api)
    output = api.call("jobs/" + job["jobId"])["steps"][0]["results"][0]
    content = api.request("GET", "media/" + output["renditionId"] + "/file").content
    copy = upload(api, content)
    assert copy["synthetic"] and copy["origin"] != "photo"
    assert api.request("GET", "media/" + copy["renditionId"] + "/file").content == content
    assert output["owner"] == "admin"
    api.call(
        "plans",
        dict(
            purpose="preview",
            brief="实拍",
            hardConstraints=dict(origin="photo"),
            outputs=[dict(key="reuse", operation="reuse", inputs=[copy["renditionId"]])],
        ),
        422,
    )


def test_specific_variant_blocks_foreign_media(api):
    a = product(api)
    media = upload(api, image("purple"))
    base = dict(
        purpose="preview",
        brief="找指定包装",
        hardConstraints={"skuId": "K35", "packId": "B"},
        outputs=[dict(key="reuse", operation="reuse", inputs=[media["renditionId"]])],
    )
    api.call("plans", base, 422)
    api.call("plans", dict(base, assetId=a["assetId"]), 422)
    base["outputs"][0]["inputs"] = [a["content"]["media"][0]["renditionId"]]
    assert not api.call("plans", dict(base, assetId=a["assetId"]))["gaps"]


def test_withdraw_one_revision_does_not_replace_or_disable_another(api):
    reviewer = api.user("reviewer")
    rev = release(reviewer, product(api))
    previous = api.call("assets/" + rev["assetId"])
    req = target(rev)
    resolution = api.call("resolve", req)
    pkg = api.call("packages", dict(resolveId=resolution["resolveId"]))
    auth = api.call(
        "packages/" + pkg["packageId"] + "/authorize",
        dict(useId="test", manifestHash=pkg["manifestHash"], actionHash=digest("use")),
    )
    grant = dict(targetId=rev["revisionId"], purpose="preview", consumer="shop", until=now(300))
    api.call("grants", grant)
    draft = api.call(
        "drafts/" + previous["draftId"], {"name": "K35-B · 审核中"}, etag=previous["etag"]
    )
    names = dict(purpose="preview", contextRef="project", items=[dict(key="i", name=draft["name"])])
    assert api.call("resolve", names)["status"] == "blocked"
    new = release(reviewer, draft)
    url = "revisions/" + rev["revisionId"] + "/withdraw"
    reviewer.call(url, dict(reason="version error"), 403)
    api.call(url, dict(reason="version error"), key="stop")
    api.call(url, dict(reason="version error"), key="stop")
    api.call(url, dict(reason="version error"), 409)
    assert api.call("resolve", req)["status"] == "blocked"
    api.call(auth["files"][0]["path"], code=403)
    api.call("grants", grant, 409)
    for rid in (rev["revisionId"], "removed"):
        api.user("partner").call(
            "requests", dict(revisionId=rid, purpose="preview", contextRef="p", note="review"), 404
        )
    assert api.call("grants")["items"][0]["status"] == "revoked"
    assert api.call("resolve", target(new))["status"] == "ready"
    latest, old = api.call("assets/" + rev["assetId"] + "/revisions")["items"]
    assert not latest["withdrawal"] and old["withdrawal"]["reason"] == "version error"
    api.call("revisions/" + new["revisionId"] + "/withdraw", dict(reason="correct label"))
    assert not api.call("search", dict(purpose="preview", text="审核中"))["eligible"]
    a = api.call("assets/" + rev["assetId"])
    restored = api.call(
        "assets/" + rev["assetId"] + "/restore", dict(revisionId=rev["revisionId"], etag=a["etag"])
    )
    assert restored["status"] == "draft"
    assert release(reviewer, restored)["seq"] == 3
