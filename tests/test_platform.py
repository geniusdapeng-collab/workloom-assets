import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from PIL import Image

from assets import worker
from assets.core import bootstrap, digest, now, uid
from assets.server import app


def image(color):
    buf = BytesIO()
    Image.new("RGB", (320, 320), color).save(buf, format="PNG")
    return buf.getvalue()


def upload(api, data, mime="image/png", origin="photo"):
    ticket = api.call(
        "uploads", dict(name="样本", mime=mime, origin=origin, sha256=digest(data), bytes=len(data))
    )
    return api.call(
        f"uploads/{ticket['uploadId']}/complete", dict(base64=base64.b64encode(data).decode())
    )


def product(api):
    front = upload(api, image("#efece1"))
    doc = upload(api, b"SKU,capacity\nK35,350 mL", "text/csv", "document")
    return api.call(
        "assets",
        dict(
            kind="product",
            name="K35 · 手冲壶",
            content=dict(
                truth="verified",
                fields=dict(skuId="K35", packId="B"),
                aliases=["浅色壶"],
                requiredViews=["front"],
                claims=[
                    dict(
                        field="capacity",
                        value=350,
                        unit="mL",
                        locator="row 2",
                        sourceId=doc["sourceId"],
                        verdict="supported",
                    )
                ],
                media=[dict(role="front", renditionId=front["renditionId"])],
            ),
        ),
    )


def approved(api, a, purposes=None):
    return api.call(
        "reviews",
        dict(
            draftId=a["draftId"],
            hash=a["hash"],
            decision="approve",
            note="逐项核对",
            purposes=purposes or ["preview"],
            checks=["facts", "media", "consistency"],
        ),
    )


def release(api, a, purposes=None):
    review = approved(api, a, purposes)
    return api.call(
        "releases",
        dict(
            draftId=a["draftId"],
            reviewId=review["reviewId"],
            hash=a["hash"],
            previousRevisionId=a["revisionId"],
            purposes=purposes or ["preview"],
        ),
    )


def target(r):
    return dict(
        purpose="preview",
        contextRef="project",
        items=[
            dict(
                key="item",
                assetId=r["assetId"],
                revisionId=r["revisionId"],
                fields=["capacity"],
                media={"role": "front", "origin": "photo", "aspect": "1:1"},
                skuId="K35",
                packId="B",
            )
        ],
    )


def run(api):
    info = api.call("me")
    return worker.tick(app.state.pool, info["tenant"], info["workspace"])


def submit(api, outputs, **opts):
    p = api.call("plans", dict(brief="制作", purpose="preview", outputs=outputs))
    return api.call("jobs", dict(planId=p["planId"], planHash=p["planHash"], **opts))


def test_unauthenticated_and_tenant_scope(api, platform):
    assert api.http.get("/v1/assets").status_code == 401
    assert not api.call("assets")["items"]
    token = uid("token") + uid("token")
    bootstrap(platform[0], "other", api.call("me")["workspace"], "admin", token)
    other = type(api)(api.http, token)
    a = product(api)
    assert not other.call("assets")["items"]
    other.call("assets/" + a["assetId"], code=404)
    other.call("media/" + a["content"]["media"][0]["renditionId"], code=404)
    assert not other.call("events")["items"]
    outsider = api.user("consumer")
    outsider.call("assets", code=403)
    outsider.call("assets", {}, 403)
    outsider.call("search", dict(purpose="preview", scope="workspace"), 403)


def test_file_input_and_creator(api):
    photo = image("red")
    for mime, size, status in [
        ("image/bmp", 1, 415),
        ("image/png", 0, 422),
        ("image/png", 33554433, 413),
    ]:
        api.call(
            "uploads",
            dict(name="file", bytes=size, sha256=digest(photo), origin="photo", mime=mime),
            status,
        )
    up = api.call(
        "uploads",
        dict(name="image", mime="image/png", origin="photo", bytes=3, sha256=digest(b"abc")),
    )
    api.call("uploads/" + up["uploadId"] + "/complete", {"base64": "YWJj"}, 422)
    api.call("uploads/" + up["uploadId"] + "/complete", {"base64": "YQ=="}, 422)
    m = upload(api, photo)
    assert api.request("GET", "media/" + m["renditionId"] + "/file").content == photo
    assert upload(api, photo)["duplicateOf"] == m["renditionId"]
    job = submit(
        api,
        [
            dict(
                key="cut",
                operation="derive",
                params=dict(mode="crop", box=[0, 0, 0.5, 0.5]),
                inputs=[m["renditionId"]],
            )
        ],
    )
    assert run(api)
    assert api.call("jobs/" + job["jobId"])["status"] == "completed"


def test_optimistic_lock_and_replay(api):
    a = product(api)
    path = "drafts/" + a["draftId"]

    def change(name):
        return api.request("PATCH", path, {"name": name}, etag=a["etag"]).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(change, ["春", "冬"])) == [200, 412]
    data = {"name": "日常 / <&>", "kind": "character", "content": {"truth": "fiction"}}
    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(lambda _: api.call("assets", data, key="same"), range(5)))
    assert len({r["assetId"] for r in results}) == 1
    api.call("assets", {**data, "name": "别名"}, 409, "same")
    assert api.call("assets?q=日常")["items"][0]["name"] == data["name"]


def test_review_publish_and_batch(api):
    a = product(api)
    reviewer = api.user("reviewer")
    bad = api.request(
        "POST",
        "reviews",
        dict(
            draftId=a["draftId"],
            hash=a["hash"],
            decision="approve",
            checks=["facts", "media", "consistency"],
            purposes=["preview"],
            note="本人",
        ),
    )
    assert bad.status_code == 403
    review = approved(reviewer, a)
    req = dict(
        draftId=a["draftId"],
        reviewId=review["reviewId"],
        hash=a["hash"],
        previousRevisionId=None,
        purposes=["preview"],
    )
    with ThreadPoolExecutor(2) as pool:
        assert sorted(
            pool.map(lambda _: reviewer.request("POST", "releases", req).status_code, range(2))
        ) == [201, 409]
    path = "assets/" + a["assetId"]
    old = api.call(path)
    changes = dict(draftId=old["draftId"], etag=old["etag"], fields={"tone": "蓝色"})
    api.call("batch", {"items": [changes, changes]}, 412)
    assert api.call(path) == old
    result = api.call("batch", {"items": [changes]})["items"][0]
    assert result["content"]["fields"]["tone"] == "蓝色"
    restored = api.call(path + "/restore", dict(revisionId=old["revisionId"], etag=result["etag"]))
    assert restored["content"] == old["content"]
    assert release(reviewer, restored)["seq"] == 2
    assert len(api.call(path + "/revisions")["items"]) == 2


def test_rights_and_signed_package(api):
    r = release(api.user("reviewer"), product(api))
    p = api.user("partner", consumer="shop")
    b = target(r)
    assert p.call("resolve", b)["status"] == "blocked"
    req = p.call(
        "requests",
        dict(
            revisionId=r["revisionId"], purpose="preview", contextRef="project", note="制作详情页"
        ),
    )
    access = api.call(
        "requests/" + req["requestId"] + "/decide",
        dict(
            decision="approve",
            until=now(300),
            note="仅当前项目",
            fields=["capacity"],
            roles=["front"],
        ),
    )
    assert api.call("alerts")["items"]
    assert p.call("resolve", {**b, "contextRef": "different"})["status"] == "blocked"
    other = api.user("partner", consumer="shop")
    assert other.call("resolve", b)["status"] == "blocked"
    res = p.call("resolve", b, key="first")
    assert res["status"] == "ready" and res["items"][0]["claims"][0]["value"] == 350
    pkg = p.call("packages", dict(resolveId=res["resolveId"]))
    signed = base64.b64decode(pkg["canonical"])
    assert digest(signed) == pkg["manifestHash"]
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(p.call("me")["publicKey"])).verify(
        bytes.fromhex(pkg["signature"]), signed
    )
    path = "packages/" + pkg["packageId"] + "/authorize"
    auth = dict(actionHash=digest("use"), manifestHash=pkg["manifestHash"], useId="act1")
    d = p.call(path, auth, key="authorize")
    other.call(path, auth, 404)
    p.call(path, {**auth, "actionHash": digest("other")}, 409)
    f = d["files"][0]["path"]
    assert p.request("GET", f).content == image("#efece1")
    p.call("usages", dict(decisionId=d["decisionId"], stage="preview", resultHash=digest("done")))
    assert "usage" in {x["kind"] for x in api.call("impacts?grantId=" + access["grantId"])["items"]}
    api.call("grants/" + access["grantId"] + "/revoke", {"reason": "结束"})
    p.call(f, code=403)
    p.call(path, auth, 403)
    p.call(path, auth, 403, key="authorize")
    p.call("resolve", b, 403, key="first")


def test_search_and_wrong_sku(api):
    old = upload(api, image("white"))
    r = release(api.user("reviewer"), product(api))
    request = dict(
        intent="same-product-new-package",
        purpose="preview",
        must=dict(skuId="K35", packId="B", view="front"),
        reference=dict(renditionId=old["renditionId"], regionNormalized=[0.2, 0.3, 0.5, 0.4]),
    )
    assert api.call("search", request)["eligible"][0]["revisionId"] == r["revisionId"]
    request["must"]["packId"] = "wrong"
    assert not api.call("search", request)["eligible"]
    request["reference"]["regionNormalized"] = [0, 0, 2, 1]
    api.call("search", request, 422)
    b = target(r)
    b["items"][0]["packId"] = "A"
    res = api.call("resolve", b)
    assert res["status"] == "blocked"
    api.call("packages", dict(resolveId=res["resolveId"]), 422)


def test_real_synthetic_partial_and_retry(api):
    job = submit(
        api,
        [
            dict(
                key="sky",
                operation="scene",
                params={"views": ["front"], "width": 256, "height": 256},
            ),
            dict(
                key="crop",
                operation="derive",
                params={"mode": "crop", "box": [0, 0, 0.7, 0.7]},
                dependsOn=["sky"],
            ),
            dict(key="bad", operation="character", params={"width": 0}),
        ],
    )
    for _ in range(3):
        assert run(api)
    path = "jobs/" + job["jobId"]
    result = api.call(path)
    assert result["status"] == "partial"
    scene, derived, bad = result["steps"]
    assert scene["results"][0]["owner"] == "admin"
    assert api.call("receipts/" + scene["receiptId"])["status"] == "completed"
    assert derived["results"][0]["synthetic"]
    asset = api.call(
        "assets",
        dict(
            name="原址",
            kind="scene",
            content=dict(
                truth="verified",
                media=[dict(role="front", renditionId=derived["results"][0]["renditionId"])],
            ),
        ),
    )
    assert any(g["code"] == "CREATIVE_ONLY" for g in asset["gaps"])
    api.call(path + "/retry", {"reason": "重做失败项"})
    assert run(api)
    assert api.call(path)["steps"][0] == scene
    api.call(path + "/retry", {"reason": "再试"}, 409)


def test_budget_race_and_unknown(api, monkeypatch):
    monkeypatch.setenv("ASSETS_COSTS", '{"scene":10}')
    budget = api.call("budgets", dict(currency="CNY", capMinor=10, label="test"))

    def submit_job(n):
        p = api.call(
            "plans",
            dict(
                purpose="preview",
                brief="测试场景",
                outputs=[dict(key="a", operation="scene", params={"seed": n})],
            ),
        )
        return api.request(
            "POST",
            "jobs",
            dict(planId=p["planId"], planHash=p["planHash"], budgetRef=budget["budgetRef"]),
        )

    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(submit_job, [1, 2]))
    assert sorted(r.status_code for r in attempts) == [202, 403]
    with app.state.pool.connection() as c:
        s = worker.worker(c, "tenant", api.call("me")["workspace"])
        j, step = worker.claim(s)
        j["leaseUntil"] = now(-1)
        s.save("job", j["jobId"], j)
    assert not run(api)
    path = "jobs/" + j["jobId"]
    assert api.call(path)["status"] == "unknown"
    api.call(path + "/retry", {"reason": "不可重发"}, 409)
    assert api.call("budgets")["items"][0]["reservedMinor"] == 10
    api.call(
        path + "/reconcile",
        dict(key="a", outcome="not-accepted", evidence="本地执行器未运行", actualMinor=0),
    )
    run(api)
    api.call(path + "/retry", dict(reason="仅补本单"))
    api.call(path + "/cancel", dict(reason="取消"))
    assert api.call("budgets")["items"][0]["reservedMinor"] == 0


def test_evaluation_and_arbiter(api):
    ids = [x["id"] for x in api.call("cases")["items"]]
    assert len(ids) == 60
    experiment = api.call("evaluations", {"cases": ids})
    assert len(experiment["ballots"]) == 180 and "arm" not in experiment["ballots"][0]
    reviewers = [api, api.user("reviewer"), api.user("reviewer")]
    experiment = api.call("evaluations", {"cases": [ids[0]]})
    path = "evaluations/" + experiment["evaluationId"]
    for actor, passed in zip(reviewers, [True, False, True], strict=True):
        for row in experiment["ballots"]:
            body = dict(ballotId=row["id"], passed=passed, note="测试", minutes=1)
            actor.call(path + "/vote", body)
            actor.call(path + "/vote", body, 409)
    assert api.call(path)["metrics"]["C"]["accepted"] == 1
