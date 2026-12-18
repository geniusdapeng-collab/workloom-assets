"""Content revision, review and evidence lifecycle."""

from copy import deepcopy

from .core import digest, future, now, require, seq, string, strings, uid

KINDS = ("character", "product", "scene", "collection")
TEMPLATES = {
    "character": ["front", "side", "back"],
    "product": ["front", "back", "label"],
    "service": ["arrival", "process", "result"],
    "scene": ["front", "reverse"],
    "apparel": ["front", "back", "fabric"],
    "equipment": ["front", "ports", "plate"],
    "food": ["front", "ingredients", "nutrition"],
}


def gap(code, key, action="request-evidence"):
    return {"code": code, "key": key, "nextActions": [action]}


def validate(s, kind, c, asset_id):
    require(isinstance(c, dict) and len(str(c)) < 150000)
    require(c.get("truth") in ("verified", "fiction", "pending"))
    for field in ("aliases", "themes", "requiredViews"):
        strings(c.get(field, []))
    fields = c.get("fields", {})
    require(isinstance(fields, dict) and isinstance(c.get("translations", {}), dict))
    gaps = []
    if c["truth"] == "pending":
        gaps.append(gap("UNVERIFIED", "truth"))
    checks = {}
    for claim in seq(c.get("claims", [])):
        key = string(claim["field"])
        string(claim["locator"], 500)
        source = s.find("media", claim["sourceId"])
        require(claim.get("verdict") in ("supported", "disputed"))
        require(claim.get("value") is not None)
        value = digest([claim["value"], claim.get("unit")])
        if claim["verdict"] == "disputed" or (key in checks and checks[key] != value):
            gaps.append(gap("CONFLICT", key))
        if source.get("synthetic") and c["truth"] != "fiction":
            gaps.append(gap("SYNTHETIC_EVIDENCE", key))
        if claim.get("validUntil") and not future(claim["validUntil"]):
            gaps.append(gap("EXPIRED", key))
        if key in ("price", "stock", "promotion", "价格", "库存", "活动") and not claim.get(
            "validUntil"
        ):
            gaps.append(gap("MISSING_EXPIRY", key))
        checks[key] = value
    seen = set()
    views = set()
    for item in seq(c.get("media", []), 200):
        m = s.find("media", item["renditionId"])
        role = string(item["role"])
        if m["sha256"] not in seen:
            views.add(role)
            seen.add(m["sha256"])
        for attr in ("skuId", "packId", "lookId", "spaceId", "stateId"):
            if item.get(attr) and fields.get(attr) and fields[attr] != item[attr]:
                gaps.append(gap("VARIANT_CONFLICT", attr))
        if (
            c["truth"] == "verified"
            and m.get("synthetic")
            and role not in ("concept", "creative", "illustration")
        ):
            gaps.append(gap("CREATIVE_ONLY", role))
        if item.get("verifiedPhoto") and m["origin"] not in ("photo", "web"):
            gaps.append(gap("NOT_ORIGINAL", role))
    if (
        c["truth"] == "verified"
        and kind in ("scene", "product", "character")
        and not checks
        and not seen
    ):
        gaps.append(gap("MISSING_EVIDENCE", kind))
    if kind == "scene" and c["truth"] == "verified" and "城市地标" in c.get("themes", []):
        for key in ("location", "direction", "capturedAt"):
            if key not in checks:
                gaps.append(gap("LANDMARK_EVIDENCE", key))
    for view in c.get("requiredViews", TEMPLATES.get(fields.get("category") or kind, [])):
        if view not in views:
            gaps.append(
                gap("MISSING_VIEW", view, "request-shoot" if c["truth"] != "fiction" else "produce")
            )
    for member in seq(c.get("members", [])):
        string(member["role"])
        rev = s.find("revision", member["revisionId"])
        require(rev["assetId"] != asset_id, "CYCLE", "不能包含自身")
        loop = s.c.execute(
            """WITH RECURSIVE members(id) AS (SELECT %s::text UNION
        SELECT e.dst FROM members m JOIN edge e ON m.id=e.src AND relation='member')
        SELECT 1 FROM entity e JOIN members m ON m.id=e.id WHERE body->>'assetId'=%s LIMIT 1""",
            (member["revisionId"], asset_id),
        ).fetchone()
        require(not loop, "CYCLE", "集合循环引用")
    if kind == "collection" and not c.get("members"):
        gaps.append(gap("EMPTY_COLLECTION", "members"))
    return gaps


def update(s, a, b):
    c = b.get("content", a.get("content"))
    a.update(
        name=string(b.get("name", a.get("name"))),
        content=c,
        owner=string(b.get("owner") or a.get("owner") or s.actor),
        etag=uid("etag"),
        updatedAt=now(),
        editor=s.actor,
        status="draft",
    )
    a["gaps"] = validate(s, a["kind"], c, a["assetId"])
    a["hash"] = digest([a["name"], a["kind"], c, a["etag"]])
    a.pop("reviewId", None)
    return a


def create(s, b, **_):
    require(b["kind"] in KINDS)
    aid = uid("asset")
    a = update(
        s, dict(assetId=aid, kind=b["kind"], draftId=uid("draft"), revisionId=None, seq=0), b
    )
    return s.add("asset", aid, a)


def by_draft(s, key):
    rows = s.query("asset", "body->>'draftId'=%s", [string(key)], 1, locking="FOR UPDATE")
    require(rows, "NOT_FOUND", "草稿已更换或不可见", 404)
    require(rows[0]["status"] != "disabled", "DISABLED", "已停用", 409)
    return rows[0]


def patch(s, b, id, match, **_):
    a = by_draft(s, id)
    require(a["etag"] == match.strip('"'), "STALE", "草稿有新版本，请比较差异后刷新", 412)
    return s.save("asset", a["assetId"], update(s, a, b))


def batch(s, b, **_):
    out = []
    for row in sorted(seq(b["items"], minimum=1), key=lambda x: x["draftId"]):
        a = by_draft(s, row["draftId"])
        c = deepcopy(a["content"])
        c.setdefault("fields", {}).update(row.get("fields", {}))
        out.append(patch(s, {"content": c, "owner": row.get("owner")}, a["draftId"], row["etag"]))
    return {"items": out}


def restore(s, b, id, **_):
    a = s.find("asset", id, True)
    require(a["etag"] == b["etag"], "STALE", "草稿已更新", 412)
    rev = revision(s, id, b["revisionId"])
    a["draftId"] = uid("draft")
    require(a["status"] != "disabled", "DISABLED", "已停用", 409)
    return s.save("asset", id, update(s, a, rev))


def revision(s, id, rev, **_):
    r = s.find("revision", rev)
    require(r["assetId"] == id, "NOT_FOUND", "版本不属于指定主体", 404)
    return r


def disable(s, b, id, **_):
    s.lock("access")
    a = s.find("asset", id, True)
    a.update(status="disabled", reason=string(b["reason"], 1000), updatedAt=now())
    return s.save("asset", id, a)


def review(s, b, **_):
    a = by_draft(s, b["draftId"])
    require(a["hash"] == b["hash"], "STALE", "内容有变更，需重新审核", 409)
    require(b["decision"] in ("approve", "return"))
    checks = strings(b.get("checks", []))
    purposes = strings(b.get("purposes", []))
    if b["decision"] == "approve":
        require(
            {"facts", "media", "consistency"} <= set(checks) and purposes,
            "CHECKS",
            "请核对事实、素材与一致性及用途",
        )
        require(
            a["editor"] != s.actor or a["content"]["truth"] == "fiction",
            "SECOND_REVIEW",
            "真实资料需另一人复核",
            403,
        )
        for p in purposes:
            s.purpose(p)
        a["status"] = "verified"
    else:
        a["status"] = "returned"
    a["reviewId"] = uid("review")
    s.save("asset", a["assetId"], a)
    return s.add(
        "review",
        a["reviewId"],
        dict(
            reviewId=a["reviewId"],
            draftId=a["draftId"],
            hash=a["hash"],
            decision=b["decision"],
            reviewer=s.actor,
            note=string(b["note"], 2000),
            purposes=purposes,
            checks=checks,
            createdAt=now(),
        ),
    )


def release(s, b, **_):
    a = by_draft(s, b["draftId"])
    purposes = strings(b["purposes"], 1)
    require(
        a["hash"] == b["hash"]
        and a.get("reviewId") == b["reviewId"]
        and a["revisionId"] == b["previousRevisionId"]
        and a["status"] == "verified",
        "STALE",
        "审核内容或发布指针已变更",
        409,
    )
    reviewer = s.find("review", a["reviewId"])
    require(set(purposes) <= set(reviewer["purposes"]), "SCOPE", "用途不在本次审核范围", 403)
    for p in purposes:
        s.purpose(p)
    c = a["content"]
    gaps = validate(s, a["kind"], c, a["assetId"])
    blockers = [
        g for g in gaps if g["code"] != "MISSING_VIEW" or g["key"] in c.get("requiredViews", [])
    ]
    require(not blockers, "GAPS", "请先解决必要项", 422, blockers)
    rid = uid("rev")
    snap = {k: a[k] for k in ("assetId", "kind", "name", "content", "reviewId", "hash")}
    snap.update(
        revisionId=rid,
        purposes=purposes,
        createdAt=now(),
        seq=a["seq"] + 1,
        parentId=a["revisionId"],
    )
    s.add("revision", rid, snap)
    s.link(rid, a["assetId"], "version")
    for field, key in (("media", "renditionId"), ("claims", "sourceId"), ("members", "revisionId")):
        for item in c.get(field, []):
            s.link(rid, item[key], "member" if field == "members" else field)
    a.update(status="published", revisionId=rid, seq=snap["seq"], etag=uid("etag"), updatedAt=now())
    s.save("asset", a["assetId"], a)
    return snap


def listing(s, q, **_):
    cond = ["true"]
    args = []
    for field in ("kind", "status", "owner"):
        if q.get(field):
            cond.append("body->>%s=%s")
            args.extend([field, q[field]])
    if q.get("q"):
        cond.append("""(body->>'name' ILIKE %s OR body->'content'->'aliases' ? %s OR id=%s
            OR body->'content'->'fields'->>'skuId'=%s OR (body->'content'->'translations')::text ILIKE %s)""")
        args.extend(["%" + q["q"] + "%", q["q"], q["q"], q["q"], "%" + q["q"] + "%"])
    return s.page("asset", q, " AND ".join(cond), args)
