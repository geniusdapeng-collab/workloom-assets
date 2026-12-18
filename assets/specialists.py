"""Specialists share an immutable brief; only the coordinator proposes executable steps."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .access import withdrawn
from .core import Problem, digest, future, require, strings

PROFILES = {
    "人物造型": (
        "character",
        ("lookId", "outfit", "expression", "pose"),
        "核对造型与动作连续性，真人事实只用已核资料",
    ),
    "商品实物": (
        "product",
        ("skuId", "packId", "capacity", "material"),
        "核对型号、当期包装和容量。只用原片证明商品",
    ),
    "场景空间": (
        "scene",
        ("spaceId", "stateId", "cameraId", "direction"),
        "按空间、时段、机位逐一查证，创意层独立制作",
    ),
}
KNOWLEDGE = {
    "科幻": ("energy", "materials", "supports", "clearance"),
    "乡村田园": ("region", "month", "crop", "farmStage"),
    "风景名胜": ("location", "lookout", "direction", "waterLevel"),
    "城市地标": ("location", "direction", "capturedAt", "buildingPhase"),
    "地域风土人情": ("community", "period", "occasion", "tool", "action"),
}


class Opinion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rationale: str = Field(max_length=600)
    verification: list[str] = Field(max_length=8)
    missing: list[str] = Field(max_length=12)
    design: str = Field(max_length=1000)


def consult(model, expert, instruction, brief, anchors):
    # No URLs, tools, credentials, media or other projects are available to the model.
    req = {
        "model": model,
        "stream": False,
        "format": Opinion.model_json_schema(),
        "options": {"temperature": 0, "num_predict": 600},
        "messages": [
            {
                "role": "system",
                "content": expert + "。" + instruction + "。只给建议，不能确认事实或授权。",
            },
            {
                "role": "user",
                "content": json.dumps({"brief": brief, "checks": anchors}, ensure_ascii=False),
            },
        ],
    }
    try:
        r = httpx.post(
            "http://127.0.0.1:11434/api/chat",
            json=req,
            trust_env=False,
            timeout=35,
            follow_redirects=False,
        )
        r.raise_for_status()
        report = Opinion.model_validate_json(r.json()["message"]["content"])
        return dict(
            model=model,
            requestHash=digest(req),
            result=report.model_dump(),
            tokens=r.json().get("eval_count"),
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise Problem(
            503, "SPECIALIST_UNAVAILABLE", "本地专家未返回可核验结果，请检查模型服务"
        ) from exc


def examine(task):
    name, dependencies, facts, disputed, brief, model = task
    required, instruction = dependencies
    result = dict(
        specialist=name,
        verified={k: facts[k] for k in required if k in facts},
        missing=[k for k in required if k not in facts],
        conflicts=sorted(set(required) & disputed),
        instruction=instruction,
    )
    if name == "乡村田园" and "month" in facts and "farmStage" in facts:
        timetable = facts.get("cropCalendar", {})
        if isinstance(timetable, dict):
            allowed = timetable.get(str(facts["month"]))
            if allowed and facts["farmStage"] not in allowed:
                result["conflicts"].append("cropCalendar")
    if (
        name == "地域风土人情"
        and facts.get("occasion") == "日常"
        and facts.get("costume") == "典礼专用"
    ):
        result["conflicts"].append("occasion")
    if name == "城市地标" and facts.get("replica") and "原址" in brief:
        result["conflicts"].append("replica")
    if name == "风景名胜" and facts.get("mirrored") and "实景" in brief:
        result["conflicts"].append("direction")
    if name == "科幻" and facts.get("clearance") == 0 and "通行" in brief:
        result["conflicts"].append("clearance")
    if model:
        result["advisory"] = consult(model, name, instruction, brief, required)
    return result


def coordinate(s, b, asset, advice, cards):
    brief = b["brief"]
    owner = advice["owner"]
    tasks = {owner: PROFILES[owner][1:]}
    if re.search("人物|角色|讲解员|模特", brief):
        tasks["人物造型"] = PROFILES["人物造型"][1:]
    if re.search("商品|实物|手冲壶|包装", brief):
        tasks["商品实物"] = PROFILES["商品实物"][1:]
    if re.search("场景|背景|空镜|空间", brief):
        tasks["场景空间"] = PROFILES["场景空间"][1:]
    for theme in advice["skills"]:
        tasks[theme] = (KNOWLEDGE[theme], "，".join(cards[theme]["steps"]))
    facts = {}
    disputed = set()
    content = (asset or {}).get("content", {})
    if asset and asset["revisionId"]:
        # Only reviewed evidence goes into the trusted fact set.
        revision = s.find("revision", asset["revisionId"])
        if revision["content"]["truth"] == "verified" and not withdrawn(s, revision):
            for row in revision["content"].get("claims", []):
                if row["verdict"] == "supported" and (
                    not row.get("validUntil") or future(row["validUntil"])
                ):
                    facts[row["field"]] = row["value"]
    for row in content.get("claims", []):
        if (
            row["verdict"] == "disputed"
            or row["field"] in facts
            and facts[row["field"]] != row["value"]
        ):
            disputed.add(row["field"])
    for key in disputed:
        facts.pop(key, None)
    model = None
    if b.get("localExperts") is True:
        model = os.getenv("ASSETS_OLLAMA_MODEL")
        require(model and not model.endswith("cloud"), "MODEL_NOT_CONFIGURED", "本地专家模型未配置")
        require(
            int(os.getenv("ASSETS_LOCAL_INFERENCE_MINOR", "0")) == 0,
            "NONZERO_RATE",
            "只有本地零计费模型可用于预案",
            403,
        )
    with ThreadPoolExecutor(max_workers=3) as pool:
        advice["specialists"] = list(
            pool.map(
                examine,
                [(key, value, facts, disputed, brief, model) for key, value in tasks.items()],
            )
        )
    advice["issues"] = [
        {"specialist": r["specialist"], "key": k}
        for r in advice["specialists"]
        for k in r["conflicts"]
    ]
    if advice["issues"]:
        advice["operation"] = "evidence"
    advice["referenceBoard"] = {
        "revisionId": (asset or {}).get("revisionId"),
        "candidateHash": (asset or {}).get("hash"),
        "lockedRegions": b.get("hardConstraints", {}).get("lockedRegions", []),
        "references": strings(b.get("references", [])),
    }
    for rid in advice["referenceBoard"]["references"]:
        s.find("media", rid)
    return advice
