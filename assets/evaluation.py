"""Paired plan evaluation with independent, concealed votes and third-person adjudication."""

import json
from pathlib import Path
from secrets import SystemRandom
from time import perf_counter_ns

from .agents import VERSION, agenda
from .core import digest, integer, now, require, string, strings, uid

CASES = {v["id"]: v for v in json.loads(Path(__file__).with_name("cases.json").read_text())}


def cases(**_):
    return {"items": [{k: r[k] for k in ("id", "theme", "brief", "split")} for r in CASES.values()]}


def decision(ballot):
    votes = ballot["votes"]
    if len(votes) < 2:
        return None
    if votes[0]["passed"] == votes[1]["passed"]:
        return votes[0]["passed"]
    return votes[2]["passed"] if len(votes) > 2 else None


def present(data, actor):
    pending = []
    metrics = {}
    for arm in "ABC":
        rows = [r for r in data["ballots"] if r["arm"] == arm]
        accepted = sum(decision(x) is True for x in rows)
        done = sum(decision(x) is not None for x in rows)
        metrics[arm] = {
            "total": len(rows),
            "judged": done,
            "accepted": accepted,
            "acceptance": accepted / len(rows) if done == len(rows) else None,
            "minutes": sum(v["minutes"] for x in rows for v in x["votes"]),
            "costPerAcceptedMinor": 0 if accepted else None,
            "planningMs": round(sum(x["elapsedNs"] for x in rows) / 1e6, 3),
        }
    for x in data["ballots"]:
        if decision(x) is None and actor not in {v["actor"] for v in x["votes"]}:
            pending.append({k: x[k] for k in ("id", "brief", "output", "criterion")})
    closed = all(decision(x) is not None for x in data["ballots"])
    return {
        "evaluationId": data["evaluationId"],
        "createdAt": data["createdAt"],
        "metrics": metrics
        if closed
        else {"total": len(data["ballots"]), "judged": sum(x["judged"] for x in metrics.values())},
        "status": "completed" if closed else "open",
        "ballots": pending,
        "version": data["version"],
    }


def start(s, b, **_):
    ids = strings(b["cases"], 1)
    require(len(set(ids)) == len(ids) and all(k in CASES for k in ids))
    rows = []
    for key in ids:
        case = CASES[key]
        for arm in "ABC":
            before = perf_counter_ns()
            proposal = agenda(
                case["brief"], arm, [case["theme"]] if case["theme"] != "跨域与平台" else []
            )
            elapsed = perf_counter_ns() - before
            rows.append(
                dict(
                    id=uid("ballot"),
                    arm=arm,
                    caseId=key,
                    brief=case["brief"],
                    criterion=case["criterion"],
                    snapshot=digest(case),
                    elapsedNs=elapsed,
                    output=proposal,
                    votes=[],
                )
            )
    SystemRandom().shuffle(rows)
    key = uid("eval")
    data = s.add(
        "evaluation", key, dict(evaluationId=key, createdAt=now(), version=VERSION, ballots=rows)
    )
    return present(data, s.actor)


def vote(s, b, id, **_):
    data = s.find("evaluation", id, True)
    record = next((x for x in data["ballots"] if x["id"] == b["ballotId"]), None)
    require(record and type(b["passed"]) is bool)
    require(
        decision(record) is None and s.actor not in {v["actor"] for v in record["votes"]},
        "ALREADY_DECIDED",
        "已评或已结案",
        409,
    )
    record["votes"].append(
        dict(
            actor=s.actor,
            passed=b["passed"],
            note=string(b["note"], 2000),
            minutes=integer(b["minutes"], 0, 1440),
            createdAt=now(),
        )
    )
    s.save("evaluation", id, data)
    return present(data, s.actor)


def listing(s, q, **_):
    page = s.page("evaluation", q)
    page["items"] = [
        {k: d[k] for k in ("evaluationId", "createdAt", "version")} for d in page["items"]
    ]
    return page


def detail(s, id, **_):
    return present(s.find("evaluation", id), s.actor)
