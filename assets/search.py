"""Build rank inputs only from documents in the caller's scope."""

from . import discovery, media
from .access import scopes, withdrawals
from .catalog import gap
from .core import Problem, integer, require, string
from .discovery import index
from .supply import authorized, view


def search(s, b, **_):
    s.purpose(b["purpose"])
    work = b.get("scope") == "workspace"
    require(not work or s.staff, "FORBIDDEN", "仅制作成员可查待审素材", 403)
    require(b.get("scope", "authorized-library") in ("workspace", "authorized-library"))
    ref = b.get("reference")
    image = None
    if ref:
        require(s.staff, "NOT_FOUND", "参考图不可见", 404)
        image = media.read(s, s.find("media", ref["renditionId"]))
    where = ["body->>'status'<>'disabled'"]
    args = []
    must = b.get("must", {})
    if not work:
        where.append("body->>'revisionId' IS NOT NULL")
    if "assetId" in must:
        where.append("id=%s")
        args.append(string(must["assetId"]))
    if "kind" in must:
        where.append("body->>'kind'=%s")
        args.append(string(must["kind"]))
    if not s.staff:
        where.append("""EXISTS(SELECT 1 FROM entity g WHERE g.kind='grant' AND g.body->>'targetId'=entity.body->>'revisionId'
            AND g.body->>'status'='active' AND g.body->>'consumer'=%s AND g.body->>'purpose'=%s)""")
        args.extend([s.user["consumer"], b["purpose"]])
    for field in ("skuId", "packId", "spaceId", "stateId", "lookId"):
        if field in must and work:
            where.append("body->'content'->'fields'->>%s=%s")
            args.extend([field, string(must[field])])
    # Cheap initial window for broad text-only requests. Widen on insufficient hits.
    requested = integer(b.get("limit", 20), 1, 100)
    broad = work and not any(k in must for k in ("assetId", "kind", "skuId", "packId"))
    text = b.get("text") or b.get("q") or ""
    adaptive = broad and text and not image and not must and not b.get("prefer")
    count = min(500, max(80, requested * 4)) if adaptive else 500
    page = _window(s, b, work, ref, image, where, args, broad, count)
    if count < 500 and page["bounded"] and len(page["eligible"]) < requested:
        page = _window(s, b, work, ref, image, where, args, broad, 500)
    return page


def _window(s, b, work, ref, image, where, args, broad, count):
    must = b.get("must", {})
    rows = s.query("asset", " AND ".join(where), args, count + 1)
    entries = []
    seen = set()

    def push(m, attrs, metadata):
        if not m["mime"].startswith("image/"):
            return
        seen.add(m["renditionId"])
        entries.append(
            {
                **view(m, attrs.get("role", m["role"])),
                **attrs,
                "metadata": metadata,
                "analysis": m["analysis"],
                **({"source": m["source"]} if s.staff and b.get("intent") == "source" else {}),
                "load": lambda: media.read(s, m),
            }
        )

    def many(kind, ids):
        if not ids:
            return {}
        return {
            r["id"]: r["body"]
            for r in s.c.execute(
                "SELECT id,body FROM entity WHERE kind=%s AND id=ANY(%s)",
                (kind, list(dict.fromkeys(ids))),
            )
        }

    links = []
    revisions = {} if work else many("revision", [a["revisionId"] for a in rows[:count]])
    withdrawals(s, revisions.values())
    for a in rows[:count]:
        r = a if work else revisions[a["revisionId"]]
        c = r["content"]
        if not work and not scopes(s, r, b):
            continue
        if not work and c.get("members"):
            # Apply the same dependency rules as resolution before exposing collection hits.
            try:
                authorized(s, r, b, [], [])
            except Problem as exc:
                if exc.code != "REVOKED":
                    raise
                continue
        for link in c.get("media", []):
            if not work and not scopes(s, r, b, roles=[link["role"]]):
                continue
            links.append((r, link))
            if len(links) >= count:
                break
        if len(links) >= count:
            break
    ids = (
        index.nearest(
            s,
            image,
            b.get("text") or b.get("q") or "",
            (ref or {}).get("regionNormalized"),
            limit=count,
        )
        if broad
        else []
    )
    by_id = many("media", [link["renditionId"] for _, link in links] + ids)
    for r, link in links:
        c = r["content"]
        m = by_id[link["renditionId"]]
        attrs = {k: r[k] for k in ("assetId", "kind", "name", "revisionId")}
        attrs["role"] = link["role"]
        if m["origin"] == "web" and link.get("verifiedPhoto") is True:
            attrs["origin"] = "photo"
        metadata = {
            "mediaName": m["metadata"].get("name", ""),
            **m["metadata"],
            **c.get("fields", {}),
            **link,
            "aliases": c.get("aliases", []),
            "themes": c.get("themes", []),
            "truth": c["truth"],
        }
        if not s.staff:
            metadata = {"view": link.get("view", link["role"])}
        push(m, attrs, metadata)
    if broad:
        for rid in ids:
            if rid not in seen and rid in by_id:
                m = by_id[rid]
                push(m, {"name": m["metadata"].get("name", m["role"])}, m["metadata"])
    if broad and len(entries) < count:
        for m in s.query("media", "body->>'mime' LIKE 'image/%%'", [], count):
            if m["renditionId"] not in seen:
                push(m, {"name": m["metadata"].get("name", m["role"])}, m["metadata"])
                if len(entries) >= count:
                    break
    ranked = discovery.rank({**b, "scope": "authorized-library"}, entries, image)
    if not s.staff:
        for row in ranked:
            row.pop("metadata", None)
    code = (
        "CURRENT_PACK_PHOTO_MISSING"
        if b.get("intent") == "same-product-new-package"
        else "NO_MATCH"
    )
    return {
        "status": "ready" if ranked else "partial",
        "eligible": ranked,
        "gaps": [] if ranked else [gap(code, must.get("view", "search"), "request-shoot")],
        "externalRequests": 0,
        "chargeMinor": 0,
        "bounded": len(entries) >= count or (s.staff and len(rows) > count),
        "candidateWindow": count,
    }
