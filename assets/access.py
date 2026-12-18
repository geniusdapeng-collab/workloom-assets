"""Access between workspaces and applications, independent of image rights."""

from .core import digest, future, integer, now, require, string, strings, uid


def identities(s, **_):
    return {
        "items": s.c.execute("""SELECT actor AS id,actor,consumer,role,purposes,enabled,expires AS "expiresAt"
        FROM principal ORDER BY actor""").fetchall()
    }


def provision(s, b, **_):
    role = b["role"]
    require(role in ("admin", "editor", "reviewer", "rights", "partner", "consumer"))
    token = string(b["token"], 256)
    require(
        len(token) >= 32 and token.isascii() and token.isprintable(),
        "TOKEN_LENGTH",
        "请使用至少 32 位随机密钥",
    )
    purposes = strings(b["purposes"], 1)
    require("*" not in purposes or role == "admin")
    if b.get("expiresAt"):
        require(future(b["expiresAt"]))
    actor = string(b["actor"])
    require(actor not in ("*", "system.worker"), "RESERVED", "保留身份名不可使用")
    s.c.execute(
        "INSERT INTO principal VALUES (%s,%s,%s,%s,%s,%s,%s,true,%s)",
        [
            digest(token.encode()),
            *s.scope,
            actor,
            string(b["consumer"]),
            role,
            purposes,
            b.get("expiresAt") or None,
        ],
    )
    return {"id": actor, "actor": actor, "role": role, "enabled": True}


def disable(s, b, id, **_):
    require(id != s.actor, "SELF", "不能停用自己的登录身份", 409)
    s.lock("access")
    string(b["reason"], 1000)
    require(
        s.c.execute("UPDATE principal SET enabled=false WHERE actor=%s", [id]).rowcount,
        "NOT_FOUND",
        "无此用户",
        404,
    )
    return {"id": id, "enabled": False}


def withdrawals(s, revisions):
    """Decorate an HTTP response or a batch in this request only. Snapshots stay immutable."""
    mapping = {"withdraw_" + rev["revisionId"]: rev for rev in revisions}
    if not mapping:
        return
    for rev in mapping.values():
        rev["withdrawal"] = None
    for row in s.c.execute(
        "SELECT id,body FROM entity WHERE kind='withdrawal' AND id=ANY(%s)", (list(mapping),)
    ):
        mapping[row["id"]]["withdrawal"] = row["body"]


def withdrawn(s, rev):
    if "withdrawal" not in rev:
        withdrawals(s, [rev])
    return bool(rev["withdrawal"])


def history(s, q, id, **_):
    page = s.page("revision", q, "body->>'assetId'=%s", [id])
    withdrawals(s, page["items"])
    return page


def withdraw(s, b, id, **_):
    s.lock("access")
    rev = s.find("revision", id)
    require(not withdrawn(s, rev), "WITHDRAWN", "此版已撤回", 409)
    key = "withdraw_" + id
    reason = string(b["reason"], 1000)
    result = s.add(
        "withdrawal", key, dict(revisionId=id, reason=reason, actor=s.actor, createdAt=now())
    )
    s.link(key, id, "withdrawn")
    for record in s.query("grant", "body->>'targetId'=%s AND body->>'status'='active'", [id], None):
        revoke(s, {"reason": reason}, record["grantId"])
        s.event("POST grants/{id}/revoke", record["grantId"], revisionId=id)
    return result


def grant(s, b, **_):
    s.lock("access")
    target = string(b["targetId"])
    rev = s.find("revision", target)
    require(
        not withdrawn(s, rev) and s.find("asset", rev["assetId"])["status"] != "disabled",
        "WITHDRAWN",
        "档案或版本已停止供数",
        409,
    )
    purpose = s.purpose(b["purpose"])
    require(purpose in rev["purposes"], "PURPOSE", "该用途还未发布")
    require(future(b["until"]), "EXPIRY", "结束时间必须在将来")
    key = uid("grant")
    g = dict(
        grantId=key,
        consumer=string(b["consumer"]),
        purpose=purpose,
        targetId=target,
        actor=b.get("actor") or "*",
        basis=string(b.get("basis") or "应用访问", 1000),
        until=b["until"],
        createdAt=now(),
        status="active",
        issuedBy=s.actor,
        fields=strings(b.get("fields", [])),
        roles=strings(b.get("roles", [])),
    )
    for field in ("channel", "region", "provider", "contextRef"):
        g[field] = string(b.get(field) or "*")
    s.add("grant", key, g)
    s.link(key, target, "scope")
    return g


def revoke(s, b, id, **_):
    s.lock("access")
    g = s.find("grant", id, True)
    require(g["status"] == "active", "REVOKED", "访问已收回", 409)
    g.update(status="revoked", revokedAt=now(), reason=string(b["reason"], 1000))
    return s.save("grant", id, g)


def request(s, b, **_):
    key = uid("request")
    data = dict(
        requestId=key,
        actor=s.actor,
        consumer=s.user["consumer"],
        purpose=s.purpose(b["purpose"]),
        revisionId=string(b["revisionId"]),
        contextRef=string(b["contextRef"]),
        note=string(b["note"], 1000),
        createdAt=now(),
        status="pending",
    )
    require(data["contextRef"] != "*", "PROJECT_REQUIRED", "伙伴申请需指定项目")
    s.lock("access")
    revision = s.find("revision", data["revisionId"], optional=True)
    require(
        revision
        and data["purpose"] in revision["purposes"]
        and not withdrawn(s, revision)
        and s.find("asset", revision["assetId"])["status"] != "disabled",
        "NOT_FOUND",
        "该版本暂不可申请",
        404,
    )
    return s.add("request", key, data)


def decide(s, b, id, **_):
    r = s.find("request", id, True)
    require(r["status"] == "pending", "DECIDED", "申请已处理", 409)
    require(b["decision"] in ("approve", "deny"))
    r.update(status=b["decision"], response=string(b["note"], 1000), decidedBy=s.actor)
    if r["status"] == "approve":
        rev = s.find("revision", r["revisionId"])
        g = grant(
            s,
            {
                **r,
                "targetId": r["revisionId"],
                "until": b["until"],
                "basis": r["response"],
                "fields": b.get("fields", []),
                "roles": b.get("roles", []),
            },
        )
        r.update(grantId=g["grantId"], until=g["until"], assetId=rev["assetId"])
    return s.save("request", id, r)


def requests(s, q, **_):
    if s.user["role"] in ("admin", "rights"):
        return s.page("request", q)
    return s.page("request", q, "body->>'actor'=%s", [s.actor])


def alerts(s, q, **_):
    window = integer(int(q.get("days", "14")), 1, 365) * 86400
    rows = s.c.execute(
        """SELECT body->>'targetId' AS target,body->>'grantId' AS key,body->>'until' AS expiry
        FROM entity WHERE kind='grant' AND body->>'status'='active' AND (body->>'until')::timestamptz<=%s
        UNION ALL SELECT id,claim->>'field',claim->>'validUntil' FROM entity CROSS JOIN LATERAL
         jsonb_array_elements(CASE WHEN kind='asset' THEN body->'content'->'claims' END) claim
         WHERE kind='asset' AND (claim->>'validUntil')::timestamptz<=%s ORDER BY expiry LIMIT 500""",
        [now(window), now(window)],
    ).fetchall()
    return {
        "items": [
            dict(
                key=r["key"],
                targetId=r["target"],
                until=r["expiry"],
                code="EXPIRING" if future(r["expiry"]) else "EXPIRED",
            )
            for r in rows
        ]
    }


def events(s, q, **_):
    cursor = integer(int(q.get("cursor", 0)), 0, 2**63 - 1)
    rows = s.c.execute(
        """SELECT seq AS "eventId",actor,action,target,recorded,detail FROM outbox WHERE seq>%s
        ORDER BY seq LIMIT %s""",
        [cursor, integer(int(q.get("limit", 100)), 1, 100)],
    ).fetchall()
    return {"items": rows, "nextCursor": rows[-1]["eventId"] if rows else cursor}


def impacts(s, q, **_):
    target = string(q.get("revisionId") or q.get("grantId") or q.get("renditionId"))
    rows = s.c.execute(
        """WITH RECURSIVE refs(id) AS (SELECT %s::text UNION
        SELECT e.src FROM refs r JOIN edge e ON r.id=e.dst)
        SELECT kind,id,body->>'contextRef' AS "contextRef",body->>'consumer' AS consumer,
        body->>'stage' AS stage,body->>'createdAt' AS "createdAt"
        FROM refs JOIN entity USING(id) ORDER BY serial DESC LIMIT 500""",
        [target],
    ).fetchall()
    return {"items": rows}


def scopes(s, rev, ctx, fields=(), roles=(), target=None):
    if ctx["purpose"] not in rev["purposes"] or withdrawn(s, rev):
        return []
    if s.staff:
        return ["workspace"]
    matches = []
    for row in s.query(
        "grant",
        "body->>'targetId'=%s AND body->>'consumer'=%s AND body->>'status'='active'",
        [target or rev["revisionId"], s.user["consumer"]],
        None,
    ):
        if (
            row["purpose"] != ctx["purpose"]
            or row["actor"] not in ("*", s.actor)
            or not future(row["until"])
        ):
            continue
        if any(
            row[k] != "*" and row[k] != ctx.get(k)
            for k in ("channel", "region", "provider", "contextRef")
        ):
            continue
        if row["fields"] and not set(fields) <= set(row["fields"]):
            continue
        if row["roles"] and not set(roles) <= set(row["roles"]):
            continue
        matches.append(row["grantId"])
    return matches
