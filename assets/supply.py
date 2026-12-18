"""Resolve exact content and mint short-lived per-use receipts."""

import base64
import os
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .access import scopes, withdrawals
from .catalog import gap
from .core import canonical, digest, future, integer, now, require, seq, string, strings, uid
from .media import binary


def signing_key():
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ["ASSETS_SIGNING_KEY"]))


def public_key():
    return signing_key().public_key().public_bytes_raw().hex()


def sha(text):
    require(re.fullmatch("[0-9a-f]{64}", text))
    return text


def owned(s, kind, key):
    data = s.find(kind, key)
    require(
        data["actor"] == s.actor and data["consumer"] == s.user["consumer"],
        "NOT_FOUND",
        "记录不可见",
        404,
    )
    return data


def context(s, b):
    ctx = dict(
        consumer=s.user["consumer"],
        actor=s.actor,
        purpose=s.purpose(b["purpose"]),
        contextRef=string(b["contextRef"]),
    )
    for k in ("channel", "region", "provider"):
        ctx[k] = string(b.get(k) or "internal")
    return ctx


def view(m, role):
    return {
        **{k: m[k] for k in ("renditionId", "mime", "bytes", "sha256", "origin")},
        "role": role,
        "width": m["analysis"].get("width"),
        "height": m["analysis"].get("height"),
    }


def authorized(s, rev, ctx, fields, roles, seen=None):
    if seen is None:
        seen = set()
    rid = rev["revisionId"]
    if rid in seen:
        return []
    seen.add(rid)
    asset = s.find("asset", rev["assetId"])
    require(asset["status"] != "disabled", "REVOKED", "主体已停用", 403)
    grants = scopes(s, rev, ctx, fields, roles)
    require(grants, "REVOKED", "应用访问已失效或不在范围内", 403)
    for member in rev["content"].get("members", []):
        grants.extend(authorized(s, s.find("revision", member["revisionId"]), ctx, [], [], seen))
    return grants


def one(s, ctx, item):
    key = string(item["key"])
    require(type(item.get("required", True)) is bool)
    out = dict(key=key, required=item.get("required", True), gaps=[], candidates=[], claims=[])
    aid = item.get("assetId")
    if not aid and item.get("name"):
        matches = s.query(
            "asset",
            """EXISTS(SELECT 1 FROM entity published WHERE published.id=entity.body->>'revisionId'
                AND published.kind='revision' AND
                (published.body->>'name'=%s OR published.body->'content'->'aliases' ? %s))""",
            [string(item["name"]), item["name"]],
            None,
        )
        visible = [
            m
            for m in matches
            if m["status"] != "disabled" and scopes(s, s.find("revision", m["revisionId"]), ctx)
        ]
        require(len(visible) < 2, "AMBIGUOUS", "存在多个同名主体，请指定编号", 409)
        aid = visible[0]["assetId"] if visible else None
    rid = item.get("revisionId")
    r = s.find("revision", rid, optional=True) if rid else None
    if not aid and r and not item.get("name"):
        aid = r["assetId"]
    a = s.find("asset", aid, optional=True) if aid else None
    if not rid and a and a["revisionId"]:
        rid = a["revisionId"]
        r = s.find("revision", rid, optional=True)
    if not r or r["assetId"] != aid or a["status"] == "disabled" or not scopes(s, r, ctx):
        out["gaps"].append(gap("UNAVAILABLE", key, "request-access"))
        return out
    c = r["content"]
    fields = strings(item.get("fields", []))
    specs = item.get("media", [])
    specs = [specs] if isinstance(specs, dict) else seq(specs, 20)
    roles = [string(x["role"]) for x in specs]
    require(
        not set(item)
        - {
            "key",
            "required",
            "kind",
            "name",
            "assetId",
            "revisionId",
            "fields",
            "media",
            "truth",
            "roleId",
            "lookId",
            "setId",
            "skuId",
            "variantId",
            "packId",
            "spaceId",
            "stateId",
            "viewId",
        },
        "UNKNOWN_CONSTRAINT",
        "不支持的必要条件",
    )
    grants = authorized(s, r, ctx, fields, roles)
    out.update(
        revisionId=rid,
        assetId=aid,
        kind=r["kind"],
        name=r["name"],
        truth=c["truth"],
        grantIds=grants,
        members=[{"revisionId": x["revisionId"], "role": x["role"]} for x in c.get("members", [])],
    )
    attrs = {**c.get("fields", {}), "kind": r["kind"], "truth": c["truth"]}
    attrs.setdefault("variantId", attrs.get("skuId"))
    for attr in (
        "kind",
        "truth",
        "roleId",
        "lookId",
        "setId",
        "skuId",
        "variantId",
        "packId",
        "spaceId",
        "stateId",
        "viewId",
    ):
        if attr in item and item[attr] != attrs.get(attr):
            out["gaps"].append(gap("VARIANT_MISMATCH", attr))
    for f in fields:
        candidates = [
            x
            for x in c.get("claims", [])
            if x["field"] == f
            and x["verdict"] == "supported"
            and (not x.get("validUntil") or future(x["validUntil"]))
        ]
        if candidates:
            x = candidates[0]
            out["claims"].append(
                {
                    "id": digest(x),
                    "field": f,
                    "value": x["value"],
                    "unit": x.get("unit"),
                    "validUntil": x.get("validUntil"),
                    "evidenceRef": x["sourceId"],
                    "locator": x["locator"],
                }
            )
        else:
            out["gaps"].append(gap("FIELD_UNAVAILABLE", f))
    seen = set()
    for spec in specs:
        require(
            not set(spec)
            - {
                "role",
                "origin",
                "aspect",
                "minWidth",
                "minHeight",
                "mime",
                "renditionId",
                "view",
                "clearArea",
                "cameraId",
            },
            "UNKNOWN_CONSTRAINT",
            "不支持的媒体限制",
        )
        for link in c.get("media", []):
            if spec["role"] != link["role"] or any(
                k in spec and link.get(k) != spec[k]
                for k in ("renditionId", "view", "clearArea", "cameraId")
            ):
                continue
            m = s.find("media", link["renditionId"])
            v = view(m, spec["role"])
            if m["origin"] == "web" and link.get("verifiedPhoto") is True:
                v.update(origin="photo", acquiredFrom="web")
            if (
                any(k in spec and spec[k] != v[k] for k in ("origin", "mime"))
                or m["sha256"] in seen
            ):
                continue
            w, h = v["width"] or 0, v["height"] or 0
            if w < integer(spec.get("minWidth", 0)) or h < integer(spec.get("minHeight", 0)):
                continue
            if spec.get("aspect"):
                x, y = map(int, spec["aspect"].split(":"))
                require(x > 0 and y > 0)
                if not w or w * y != h * x:
                    continue
            seen.add(m["sha256"])
            v.update(
                ordinal=len(out["candidates"]), parents=m["parents"], sourceHash=digest(m["source"])
            )
            out["candidates"].append(v)
            break
        else:
            out["gaps"].append(gap("MEDIA_UNAVAILABLE", spec["role"], "request-supplement"))
    if out["gaps"]:
        out.update(claims=[], candidates=[])
    return out


def resolve(s, b, **_):
    ctx = context(s, b)
    targets = seq(b["items"], 20, 1)
    if s.staff and len(targets) > 1:
        ids = {string(t[k]) for t in targets for k in ("assetId", "revisionId") if t.get(k)}
        docs = s.prefetch(ids)
        missing = {
            r["revisionId"]
            for r in docs.values()
            if r.get("revisionId") and r["revisionId"] not in docs
        }
        docs.update(s.prefetch(missing))
        withdrawals(s, [r for key, r in docs.items() if r.get("revisionId") == key])
        files = set()
        for t in targets:
            rev = docs.get(
                t.get("revisionId") or docs.get(t.get("assetId"), {}).get("revisionId"), {}
            )
            media_specs = t.get("media", [])
            roles = {
                m["role"]
                for m in ([media_specs] if isinstance(media_specs, dict) else seq(media_specs, 20))
            }
            files.update(
                m["renditionId"]
                for m in rev.get("content", {}).get("media", [])
                if m["role"] in roles
            )
        if len(files) <= 400:
            s.prefetch(files)
    items = [one(s, ctx, it) for it in targets]
    require(len({i["key"] for i in items}) == len(items))
    valid = [i for i in items if not i["gaps"]]
    media = [m for x in valid for m in x["candidates"]]
    kinds = {i["kind"] for i in valid if i["candidates"]}
    cap = b.get("capabilities", {})
    require(
        isinstance(cap, dict)
        and set(cap) <= {"kinds", "maxInputs", "maxBytes", "mime", "multiSubject"}
    )
    ok = (
        kinds <= set(strings(cap.get("kinds", list(kinds))))
        and len(media) <= integer(cap.get("maxInputs", 100), 0, 400)
        and sum(m["bytes"] for m in media) <= integer(cap.get("maxBytes", 2**40), 0, 2**40)
        and ("mime" not in cap or all(m["mime"] in strings(cap["mime"]) for m in media))
        and (len(kinds) < 2 or cap.get("multiSubject") is True)
        and (
            cap.get("multiSubject") is not False
            or len({i["assetId"] for i in valid if i["candidates"]}) <= 1
        )
        and len({m["sha256"] for m in media}) == len(media)
    )
    status = "ready" if len(valid) == len(items) else "partial" if valid else "blocked"
    rid = uid("resolve")
    return s.add(
        "resolution",
        rid,
        {
            **ctx,
            "resolveId": rid,
            "items": items,
            "status": status if ok else "blocked",
            "gaps": [] if ok else [gap("INPUT_COMBINATION_UNSUPPORTED", "media", "change-channel")],
            "createdAt": now(),
            "schema": "asset.resolution/v1",
            "externalRequests": 0,
            "chargeMinor": 0,
        },
    )


def verify(s, manifest):
    s.purpose(manifest["purpose"])
    for it in manifest["items"]:
        rev = s.find("revision", it["revisionId"])
        valid = authorized(
            s,
            rev,
            manifest,
            [x["field"] for x in it["claims"]],
            [m["role"] for m in it["candidates"]],
        )
        require(set(it["grantIds"]) <= set(valid), "REVOKED", "原应用访问记录失效", 403)
        require(
            all(not x["validUntil"] or future(x["validUntil"]) for x in it["claims"]),
            "EXPIRED",
            "事实已过期",
            403,
        )


def package(s, b, **_):
    s.lock("access")
    res = owned(s, "resolution", b["resolveId"])
    require(
        res["status"] != "blocked"
        and all(not i["required"] or not i["gaps"] for i in res["items"]),
        "INCOMPLETE",
        "存在未满足的必要项",
    )
    items = [i for i in res["items"] if not i["gaps"]]
    pid = uid("pkg")
    ctx = context(s, res)
    manifest = dict(**ctx, items=items, packageId=pid, schema="asset.package/v1", createdAt=now())
    verify(s, manifest)
    data = canonical(manifest)
    row = s.add(
        "package",
        pid,
        {
            **ctx,
            "packageId": pid,
            "manifest": manifest,
            "manifestHash": digest(data),
            "canonical": base64.b64encode(data).decode(),
            "signature": signing_key().sign(data).hex(),
            "keyId": digest(public_key()),
        },
    )
    for i in items:
        s.link(pid, i["revisionId"], "package")
        for g in i["grantIds"]:
            if g != "workspace":
                s.link(pid, g, "access")
    return row


def authorize(s, b, id, **_):
    s.lock("access")
    pkg = owned(s, "package", id)
    require(
        pkg["manifestHash"] == b["manifestHash"] == digest(pkg["manifest"]),
        "MANIFEST",
        "清单不匹配",
        409,
    )
    verify(s, pkg["manifest"])
    use = string(b["useId"])
    action = sha(b["actionHash"])
    key = "use_" + digest([s.actor, use])
    existing = s.find("use", key, optional=True)
    binding = {"actionHash": action, "packageId": id}
    if existing:
        require(binding == existing, "USE_CONFLICT", "使用编号已绑定不同请求", 409)
    else:
        s.add("use", key, binding)
    did = uid("decision")
    files = [
        {"renditionId": m["renditionId"], "path": f"/v1/decisions/{did}/files/{m['renditionId']}"}
        for it in pkg["manifest"]["items"]
        for m in it["candidates"]
    ]
    record = s.add(
        "decision",
        did,
        {
            **context(s, pkg),
            **binding,
            "decisionId": did,
            "useId": use,
            "files": files,
            "createdAt": now(),
            "expiresAt": now(120),
        },
    )
    s.link(did, id, "decision")
    return record


def download(s, id, mid, **_):
    s.lock("access")
    d = owned(s, "decision", id)
    require(
        future(d["expiresAt"]) and mid in {m["renditionId"] for m in d["files"]},
        "FILE_DENIED",
        "文件不在有效决定中",
        403,
    )
    verify(s, owned(s, "package", d["packageId"])["manifest"])
    return binary(s, mid)


def usage(s, b, **_):
    d = owned(s, "decision", b["decisionId"])
    key = uid("usage")
    row = s.add(
        "usage",
        key,
        {
            **context(s, d),
            "usageId": key,
            "stage": string(b["stage"]),
            "resultHash": sha(b["resultHash"]),
            "decisionId": d["decisionId"],
            "useId": d["useId"],
            "createdAt": now(),
        },
    )
    s.link(key, d["decisionId"], "receipt")
    return row
