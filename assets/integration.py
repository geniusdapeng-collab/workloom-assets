"""Integration boundary for new requests, private legacy records and project-specific reuse."""

from . import catalog
from .core import digest, now, require, string, uid
from .supply import context


def migrate_record(s, b, **_):
    identity = [string(b[k]) for k in ("instance", "legacyKind", "legacyId", "legacyVersion")]
    key = "legacy_" + digest(identity)
    fingerprint = digest(b["profile"])
    s.lock("legacy", key)
    old = s.find("legacy", key, optional=True)
    if old:
        require(old["sourceHash"] == fingerprint, "LEGACY_CONFLICT", "历史版本内容不同", 409)
        return old
    # Import drafts only. Never promote project decisions, grants or filesystem paths.
    profile = b["profile"]
    asset = catalog.create(
        s,
        {
            "kind": profile["kind"],
            "name": profile["name"],
            "content": {
                "truth": "pending",
                "fields": profile.get("fields", {}),
                "media": profile.get("media", []),
                "aliases": profile.get("aliases", []),
                "claims": profile.get("claims", []),
            },
        },
    )
    obj = s.add(
        "legacy",
        key,
        {
            "mappingId": key,
            "identity": identity,
            "sourceHash": fingerprint,
            "assetId": asset["assetId"],
            "draftId": asset["draftId"],
        },
    )
    s.link(key, asset["assetId"], "mapped")
    return obj


def supplement(s, b, **_):
    ctx = context(s, b)
    target = string(b["assetId"])
    role = string(b.get("role", "general"))
    note = string(b["note"], 1000)
    rev = string(b["revisionId"]) if b.get("revisionId") else None
    # A consumer may report a gap even if no asset is visible. The response reveals no inventory.
    key = "need_" + digest([ctx, target, role, rev, note, b.get("budgetRef")])
    s.lock("supplement", key)
    if not s.find("need", key, optional=True):
        s.add(
            "need",
            key,
            {
                **ctx,
                "supplementId": key,
                "assetId": target,
                "role": role,
                "note": note,
                "revisionId": rev,
                "createdAt": now(),
                "budgetRef": b.get("budgetRef"),
            },
        )
    return {"supplementId": key, "status": "submitted"}


def list_needs(s, q, **_):
    page = s.page("need", q) if s.staff else s.page("need", q, "body->>'actor'=%s", [s.actor])
    for n in page["items"]:
        n["responses"] = s.query("reply", "body->>'supplementId'=%s", [n["supplementId"]])
    return page


def respond(s, b, id, **_):
    need = s.find("need", id)
    rid = b.get("revisionId")
    if rid:
        rev = s.find("revision", rid)
        require(rev["assetId"] == need["assetId"] and need["purpose"] in rev["purposes"])
    key = uid("reply")
    return s.add(
        "reply",
        key,
        dict(
            responseId=key,
            supplementId=id,
            revisionId=rid,
            note=string(b["note"], 1000),
            createdAt=now(),
            actor=s.actor,
        ),
    )
