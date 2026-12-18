import json

import httpx
import pytest
from test_platform import image, release, run, submit, upload

from assets import discovery, specialists
from assets.core import now


def test_public_import_to_production(api, monkeypatch):
    report = {
        "status": "ok",
        "source": "commons",
        "candidates": [{"url": "test", "title": "sample"}],
    }
    monkeypatch.setattr(discovery, "external", lambda *a: report)
    monkeypatch.setattr(discovery, "download", lambda *a: (image("red"), "image/png"))
    j = submit(
        api,
        [
            dict(
                key="image",
                operation="external-search",
                params={"source": "commons", "query": "城市", "publicQuery": True},
            )
        ],
    )
    assert run(api)
    m = api.call("imports", dict(jobId=j["jobId"], key="image", index=0))
    assert m["origin"] == "web"
    job = submit(
        api,
        [
            dict(
                key="crop",
                operation="derive",
                inputs=[m["renditionId"]],
                params=dict(mode="crop", box=[0, 0, 0.7, 0.7]),
            )
        ],
    )
    assert run(api)
    assert api.call("jobs/" + job["jobId"])["steps"][0]["results"][0]["parents"] == [
        m["renditionId"]
    ]


@pytest.mark.parametrize(
    "brief,theme",
    [
        ("未来星舰", "科幻"),
        ("村庄", "乡村田园"),
        ("山峰", "风景名胜"),
        ("原址地标", "城市地标"),
        ("民俗社群", "地域风土人情"),
    ],
)
def test_domain_experts(api, brief, theme):
    p = api.call("plans", dict(brief=brief, purpose="preview"))
    assert theme in p["advice"]["skills"]
    assert next(r for r in p["advice"]["specialists"] if r["specialist"] == theme)["missing"]


def test_local_specialist_protocol(api, monkeypatch):
    monkeypatch.setenv("ASSETS_OLLAMA_MODEL", "local")
    payload = dict(brief="蓝围裙讲解员和乡村场站背景", purpose="preview", localExperts=True)

    def backend(url, **kw):
        assert url == "http://127.0.0.1:11434/api/chat" and not kw["json"]["stream"]
        assert "tools" not in kw["json"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "message": {
                    "content": json.dumps(
                        dict(rationale="核对", verification=["造型"], missing=[], design="统一色调")
                    )
                }
            },
        )

    monkeypatch.setattr(specialists.httpx, "post", backend)
    p = api.call("plans", payload)
    assert len(p["advice"]["specialists"]) >= 3
    assert p["advice"]["specialists"][0]["advisory"]["result"]["design"] == "统一色调"
    monkeypatch.setattr(
        specialists.httpx,
        "post",
        lambda url, **kw: httpx.Response(200, request=httpx.Request("POST", url), json={}),
    )
    api.call("plans", payload, 503)


def test_plan_checks_and_continuity(api):
    for body in (
        dict(hardConstraints={"origin": "photo", "mustGenerate": True}),
        dict(outputs=[dict(key="x", operation="scene", dependsOn=["x"])]),
        dict(outputs=[dict(key="x", operation="pose")], hardConstraints={"excludePeople": True}),
    ):
        api.call("plans", dict(brief="制作", purpose="preview", **body), 422)
    job = submit(
        api,
        [
            dict(
                key="base",
                operation="scene",
                params={
                    "views": ["front", "reverse"],
                    "times": ["day", "night"],
                    "width": 256,
                    "height": 256,
                },
            ),
            dict(
                key="qa",
                operation="inspect",
                dependsOn=["base"],
                params={"requiredViews": ["front", "reverse"]},
            ),
        ],
    )
    assert run(api) and run(api)
    actual = api.call("jobs/" + job["jobId"])
    assert actual["status"] == "completed", actual["steps"][1].get("error")
    assert len(actual["steps"][1]["results"]) > 0


def test_evidence_conflict_in_specialist(api):
    doc = upload(api, b"copy,1", "text/csv", "document")
    aid = api.call(
        "assets",
        dict(
            kind="scene",
            name="样本",
            content=dict(
                truth="verified",
                claims=[
                    dict(
                        sourceId=doc["sourceId"],
                        field=field,
                        locator="1",
                        value=val,
                        verdict="supported",
                        validUntil=now(600),
                    )
                    for field, val in (("occasion", "日常"), ("costume", "典礼专用"))
                ],
            ),
        ),
    )
    release(api.user("reviewer"), aid)
    api.call(
        "plans",
        dict(
            assetId=aid["assetId"],
            brief="民俗社群纪实",
            purpose="preview",
            hardConstraints={"truth": "verified"},
        ),
        422,
    )
