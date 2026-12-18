"""Lease one step per transaction. Compute outside the claim and settlement locks."""

import argparse
import logging
import time

from . import jobs, media, studio
from .core import Problem, Store, connect, digest, now, require, uid

logger = logging.getLogger("worker")


def worker(c, tenant, workspace):
    return Store(
        c,
        dict(
            tenant=tenant, workspace=workspace, actor="system.worker", role="worker", purposes=["*"]
        ),
    )


def terminal(s, j):
    states = {i["status"] for i in j["steps"]}
    if "unknown" in states:
        status = "unknown"
    elif j.get("cancelReason"):
        status = "cancelled"
    elif "queued" in states:
        status = "queued"
    elif states == {"completed"}:
        status = "completed"
    elif "completed" in states:
        status = "partial"
    elif states == {"blocked"}:
        status = "blocked"
    else:
        status = "failed"
    j["status"] = status
    j["updatedAt"] = now()
    s.save("job", j["jobId"], j)
    s.event("job." + status, j["jobId"], reserved=j["reservedMinor"], spent=j["actualMinor"])


def claim(s, queue=None):
    rows = s.c.execute(
        """SELECT body FROM entity WHERE kind='job' AND
      (body->>'status'='queued' OR (body->>'status'='running' AND (body->>'leaseUntil')::timestamptz<now()))
      AND (%s::text IS NULL OR body->>'status'='running' OR EXISTS (
          SELECT 1 FROM jsonb_array_elements(body->'steps') i WHERE i->>'status'='queued'
          AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(body->'steps') dep
            WHERE dep->>'status'='queued' AND (i->'dependsOn') ? (dep->>'key'))
          AND CASE i->>'operation' WHEN 'external-search' THEN 'search' WHEN 'inspect' THEN 'qa' ELSE 'render' END=%s))
      ORDER BY serial LIMIT 1 FOR UPDATE SKIP LOCKED""",
        [queue, queue],
    ).fetchall()
    for row in rows:
        j = row["body"]
        if j["status"] == "running":
            for step in j["steps"]:
                if step["status"] == "running":
                    step.update(status="unknown", error="LEASE_LOST")
            terminal(s, j)
            continue
        by_key = {i["key"]: i for i in j["steps"]}
        actor = s.c.execute(
            "SELECT role,purposes FROM principal WHERE actor=%s AND enabled AND (expires IS NULL OR expires>now())",
            [j["actor"]],
        ).fetchone()
        try:
            require(
                actor
                and actor["role"] in ("editor", "admin")
                and ("*" in actor["purposes"] or j["purpose"] in actor["purposes"]),
                "ACCESS_CHANGED",
            )
            jobs.live(s, s.find("plan", j["planId"]))
        except Problem as exc:
            for step in j["steps"]:
                if step["status"] == "queued":
                    step.update(status="blocked", error=exc.code)
                    jobs.adjust(s, j, -step["capMinor"])
            terminal(s, j)
            continue
        changed = False
        for step in j["steps"]:
            if step["status"] != "queued":
                continue
            deps = [by_key[key] for key in step["dependsOn"]]
            if any(i["status"] == "queued" for i in deps):
                continue
            if any(i["status"] != "completed" for i in deps):
                changed = True
                step.update(status="failed", error="DEPENDENCY")
                jobs.adjust(s, j, -step["capMinor"])
                continue
            op = step["operation"]
            lane = {"external-search": "search", "inspect": "qa"}.get(op, "render")
            if queue and lane != queue:
                continue
            step.update(
                status="running",
                attempt=step["attempt"] + 1,
                receiptId=uid("receipt"),
                startedAt=now(),
                resolvedInputs=step["inputs"]
                + [r["renditionId"] for i in deps for r in i["results"]],
            )
            j.update(status="running", leaseUntil=now(900))
            s.save("job", j["jobId"], j)
            return j, step
        if changed or not any(x["status"] == "queued" for x in j["steps"]):
            terminal(s, j)
    return None


def compute(pool, scope, j, step):
    from . import discovery

    params = step["params"]
    op = step["operation"]
    with pool.connection() as conn:
        s = worker(conn, *scope)
        refs = [s.find("media", rid) for rid in step["resolvedInputs"]]
        require(sum(x["bytes"] for x in refs) <= 64 * 1024**2, "TOTAL_SIZE", "素材合计超过 64 MiB")
        inputs = [media.read(s, m) for m in refs]
    if op == "external-search":
        report = discovery.external(params["source"], params["query"], params.get("limit", 5))
        return [], report
    if op == "reuse":
        return [], {}
    if op == "keyframes":
        return [
            {**row, "meta": {"timeMs": row["timeMs"]}}
            for row in discovery.keyframes(inputs[0], params.get("count", 3))
        ], {}
    metadata = [m["metadata"] for m in refs]
    if op == "inspect" and metadata and all(m.get("view") and m.get("time") for m in metadata):
        params = {
            "views": [m["view"] for m in metadata],
            "times": [m["time"] for m in metadata],
            **params,
        }
    outputs = studio.run(op, params, inputs)
    if op == "inspect":
        studio.check_continuity(outputs, metadata)
    return outputs, {}


def finish(s, j, step, result, err=None):
    job = s.find("job", j["jobId"], True)
    current = next(i for i in job["steps"] if i["key"] == step["key"])
    require(
        current["status"] == "running" and current["receiptId"] == step["receiptId"],
        "LEASE_LOST",
        "执行租约已失效",
        409,
    )
    op = step["operation"]
    if result and result[1].get("status") in ("limited", "unavailable", "invalid-response"):
        current["report"] = result[1]
        err = result[1]["status"]
    if err:
        current.update(status="failed", error=err, actualMinor=0)
    else:
        outputs, report = result
        if report:
            current["report"] = report
        rids = step["resolvedInputs"]
        records = [s.find("media", rid) for rid in rids] if op == "reuse" else []
        for item in outputs:
            origin = {
                "derive": "derived",
                "inspect": "derived",
                "composite": "composite",
                "motion": "derived",
                "keyframes": "derived",
                "sound": "derived",
            }.get(op, "generated")
            m = media.store_media(
                s,
                item["data"],
                item["mime"],
                origin,
                item["role"],
                step["receiptId"],
                item["meta"],
                rids,
                j["actor"],
            )
            records.append(m)
            s.link(m["renditionId"], j["jobId"], "production")
        current.update(
            status="completed",
            actualMinor=current["capMinor"],
            results=[{k: v for k, v in m.items() if k != "analysis"} for m in records],
        )
    current["endedAt"] = now()
    receipt = dict(
        id=current["receiptId"],
        jobId=j["jobId"],
        key=step["key"],
        operation=op,
        requestHash=digest(step),
        startedAt=step["startedAt"],
        endedAt=current["endedAt"],
        actualMinor=current["actualMinor"],
        currency=j["currency"],
        status=current["status"],
        hashes=[r["sha256"] for r in current["results"]],
        error=err,
    )
    s.add("receipt", receipt["id"], receipt)
    s.link(receipt["id"], j["jobId"], "execution")
    jobs.adjust(s, job, -step["capMinor"], current["actualMinor"])
    terminal(s, job)


def tick(pool, tenant, workspace, queue=None):
    scope = (tenant, workspace)
    with pool.connection() as c:
        work = claim(worker(c, *scope), queue)
    if not work:
        return False
    j, step = work
    try:
        result = compute(pool, scope, j, step)
        with pool.connection() as c:
            finish(worker(c, *scope), j, step, result)
    except (Problem, ValueError, KeyError, IndexError, TypeError, RuntimeError) as exc:
        # Deterministic local errors are known failures. Unexpected exits keep the lease for reconciliation.
        error = (
            exc.code
            if isinstance(exc, Problem)
            else (str(exc)[:240] if isinstance(exc, ValueError) else type(exc).__name__)
        )
        with pool.connection() as c:
            finish(worker(c, *scope), j, step, None, error)
    return True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tenant", required=True)
    p.add_argument("--workspace", required=True)
    p.add_argument("--queue", choices=["search", "qa", "render"])
    args = p.parse_args()
    pool = connect()
    try:
        while True:
            try:
                if not tick(pool, args.tenant, args.workspace, args.queue):
                    time.sleep(0.35)
            except Exception as exc:
                logger.error("worker cycle interrupted: %s", type(exc).__name__)
                time.sleep(2)
    finally:
        pool.close()


if __name__ == "__main__":
    main()
