"""Budget reservation, deduplication and lifecycle controls."""

from .access import withdrawn
from .agents import VERSION, rates
from .core import digest, integer, now, require, string, strings, uid


def budget(s, b, **_):
    key = uid("budget")
    currency = string(b["currency"])
    require(currency.isalpha() and currency.isupper() and len(currency) == 3)
    return s.add(
        "budget",
        key,
        dict(
            budgetRef=key,
            label=string(b["label"]),
            currency=currency,
            createdAt=now(),
            capMinor=integer(b["capMinor"]),
            spentMinor=0,
            reservedMinor=0,
        ),
    )


def adjust(s, j, change=0, spent=0):
    if not change and not spent:
        return
    ref = j.get("budgetRef")
    require(ref, "BUDGET", "请指定可用费用账户", 403)
    account = s.find("budget", ref, True)
    require(account["currency"] == j["currency"], "CURRENCY", "账本币种不一致", 403)
    account["reservedMinor"] += change
    account["spentMinor"] += spent
    require(
        0 <= account["reservedMinor"]
        and account["reservedMinor"] + account["spentMinor"] <= account["capMinor"],
        "BUDGET",
        "额度不足或仍有在途预占",
        403,
    )
    j["reservedMinor"] += change
    j["actualMinor"] += spent
    s.save("budget", ref, account)


def live(s, p):
    s.purpose(p["purpose"])
    require(
        p["version"] == VERSION
        and all(i["capMinor"] == rates().get(i["operation"], 0) for i in p["items"]),
        "STALE_CAPABILITY",
        "能力或费用发生变化，请重新规划",
        409,
    )
    if p.get("assetId"):
        a = s.find("asset", p["assetId"])
        require(
            a["hash"] == p["assetHash"]
            and a["status"] != "disabled"
            and not (
                a.get("revisionId")
                and a["status"] == "published"
                and withdrawn(s, s.find("revision", a["revisionId"]))
            ),
            "STALE",
            "主体已更改，请重新规划",
            409,
        )


def submit(s, b, **_):
    p = s.find("plan", b["planId"])
    live(s, p)
    require(b["planHash"] == p["planHash"], "HASH", "计划摘要已变更", 409)
    keys = strings(b.get("selectedItems", [i["key"] for i in p["items"]]), 1)
    selected = [i for i in p["items"] if i["key"] in keys]
    require(
        len(keys) == len(selected) and all(set(i["dependsOn"]) <= set(keys) for i in selected),
        "DEPENDENCY",
        "必须同时选中依赖项目",
    )
    ref = b.get("budgetRef") or None
    if ref:
        s.find("budget", ref)
    fp = digest(
        [
            p["assetId"],
            p["assetHash"],
            p["purpose"],
            p["hardConstraints"],
            selected,
            ref,
            s.user["consumer"],
            s.actor,
        ]
    )
    s.lock("job", fp)
    existing = s.query(
        "job",
        "body->>'fingerprint'=%s AND body->>'status' IN ('queued','running','unknown')",
        [fp],
        1,
    )
    if existing:
        return existing[0]
    jid = uid("job")
    steps = [
        dict(**i, status="blocked" if i["gaps"] else "queued", results=[], attempt=0)
        for i in selected
    ]
    amount = sum(i["capMinor"] for i in steps if i["status"] == "queued")
    job = dict(
        jobId=jid,
        planId=p["planId"],
        fingerprint=fp,
        actor=s.actor,
        steps=steps,
        status="queued",
        currency=p["currency"],
        budgetRef=ref,
        capMinor=amount,
        reservedMinor=0,
        actualMinor=0,
        createdAt=now(),
        brief=p["brief"],
        purpose=p["purpose"],
        assetId=p["assetId"],
    )
    if not any(i["status"] == "queued" for i in steps):
        job["status"] = "blocked"
    adjust(s, job, amount)
    s.add("job", jid, job)
    s.link(jid, p["planId"], "plan")
    return job


def cancel(s, b, id, **_):
    j = s.find("job", id, True)
    require(
        j["actor"] == s.actor or s.user["role"] == "admin",
        "JOB_OWNER",
        "仅发起人或管理员可操作此任务",
        403,
    )
    require(j["status"] in ("queued", "running"), "CLOSED", "任务已结束，不能取消", 409)
    j["cancelReason"] = string(b["reason"], 1000)
    for step in j["steps"]:
        if step["status"] == "queued":
            step["status"] = "cancelled"
            adjust(s, j, -step["capMinor"])
    if j["status"] == "queued":
        j["status"] = "cancelled"
    return s.save("job", id, j)


def retry(s, b, id, **_):
    j = s.find("job", id, True)
    require(
        j["actor"] == s.actor or s.user["role"] == "admin",
        "JOB_OWNER",
        "仅发起人或管理员可操作此任务",
        403,
    )
    require(
        j["status"] in ("partial", "failed") and "cancelReason" not in j,
        "CLOSED",
        "只能重试明确失败项",
        409,
    )
    live(s, s.find("plan", j["planId"]))
    failed = [x for x in j["steps"] if x["status"] == "failed"]
    require(
        failed and all(x["attempt"] < 2 for x in failed), "RETRY_LIMIT", "只允许一次定向修复", 409
    )
    for step in failed:
        step.update(status="queued", retryReason=string(b["reason"], 500))
        step.pop("error", None)
        adjust(s, j, step["capMinor"])
    j["status"] = "queued"
    return s.save("job", id, j)


def reconcile(s, b, id, **_):
    j = s.find("job", id, True)
    step = next((i for i in j["steps"] if i["key"] == b["key"]), None)
    require(step and step["status"] == "unknown", "NOT_UNKNOWN", "没有待核对的步骤", 409)
    spent = integer(b["actualMinor"], 0, step["capMinor"])
    require(b["outcome"] in ("not-accepted", "accounted"))
    require(not spent or b["outcome"] == "accounted")
    step.update(
        status="failed" if b["outcome"] == "not-accepted" else "accounted",
        evidence=string(b["evidence"], 1000),
        settledBy=s.actor,
        actualMinor=spent,
    )
    adjust(s, j, -step["capMinor"], spent)
    # Complete without another claim, including on installations with separate queues.
    from .worker import terminal

    terminal(s, j)
    return j
