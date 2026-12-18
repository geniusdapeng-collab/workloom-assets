"""Deterministic planning agents. They emit proposals, never perform external actions."""

import json
import os
import re

from .access import withdrawn
from .catalog import TEMPLATES, gap
from .core import canonical, digest, integer, now, require, seq, string, strings, uid
from .specialists import coordinate
from .studio import catalog


def card(name, theme, terms, anchors, process, example, counter, reviewer):
    return dict(
        name=name,
        theme=theme,
        terms=terms.split(),
        anchors=anchors.split(),
        steps=process.split("→"),
        accept=example,
        reject=counter,
        reviewer=reviewer,
        version=1,
    )


CARDS = [
    card(
        "科幻",
        "sci-fi",
        "太空 科幻 未来 星舰 舱 火星 飞船",
        "尺度 能源 支点 光源 通道",
        "建立世界规则→定尺度和接口→冻结三维结构→按机位检查锚点",
        "昼夜更替保留支点",
        "机械镜像反打",
        "结构美术",
    ),
    card(
        "乡村田园",
        "rural",
        "乡村 田园 农 村 作物 采收 农具",
        "地域 月份 物候 地块 农具",
        "核对当地作物表→确定地块与水系→核对当季动作→抽查工序",
        "同一地块同一农时",
        "同地同时播种和采收同批作物",
        "地方农技",
    ),
    card(
        "风景名胜",
        "mountain",
        "风景 名胜 景区 峰 湖泊 山 地貌 峡谷",
        "景区 观景台 水位 轮廓 朝向",
        "区分同名景区→核对山水地形→检查裁切区→标识实景和复原",
        "观景台和山峰对应",
        "左右镜像山岸",
        "景区采编",
    ),
    card(
        "城市地标",
        "city",
        "城市 地标 塔 楼 桥 建筑 滕王阁 夜景",
        "原址 年代 机位 朝向 轮廓",
        "排除仿建→核对拍摄时间→比对天际线与相邻建筑→锁定主体保护区",
        "原址夜景可证",
        "仿建或上传年份代替拍摄年",
        "建筑采编",
    ),
    card(
        "地域风土人情",
        "festival",
        "风土 人情 仪式 社群 工艺 服饰 庆典 民俗",
        "社群 年代 角色 器具 场合",
        "核实一手材料→区分演出与实录→匹配器具和动作→交由当地人员复核",
        "标明社群和场合",
        "把节庆着装当日常",
        "地方文化",
    ),
]
THEMES = {x["name"]: x for x in CARDS}
VERSION = digest(CARDS)


def abilities(s=None, **_):
    ops = catalog()
    ops.update(
        {
            "keyframes": dict(
                title="视频取帧",
                description="按时间等距采集原片帧，保留时间码",
                example={"count": 3},
                minInputs=1,
                maxInputs=1,
            ),
            "external-search": dict(
                title="联网找图",
                description="查询公开关键词，按需导入原图",
                example={"source": "commons", "query": "滕王阁", "limit": 5, "publicQuery": False},
                minInputs=0,
                maxInputs=0,
            ),
            "reuse": dict(
                title="复用原件",
                description="核对原件摘要，保持原始来源和字节",
                example={},
                minInputs=1,
                maxInputs=48,
            ),
        }
    )
    return {
        "operations": ops,
        "themes": CARDS,
        "templates": TEMPLATES,
        "version": VERSION,
        "agents": ["统筹", "人物造型", "商品实物", "场景空间"],
        "rates": rates(),
        "localExperts": bool(os.getenv("ASSETS_OLLAMA_MODEL")),
    }


def rates():
    # Deployment-specific cost attribution. Network providers never accept billing credentials here.
    data = json.loads(os.getenv("ASSETS_COSTS", "{}"))
    require(isinstance(data, dict))
    return {name: integer(price) for name, price in data.items()}


def classify(brief, themes):
    selected = []
    for name in themes:
        card = next((c for c in CARDS if name in (c["name"], c["theme"])), None)
        require(card, "UNKNOWN_THEME", "主题尚未登记")
        selected.append(card)
    return selected or [c for c in CARDS if any(word in brief for word in c["terms"])]


def agenda(brief, mode="C", themes=()):
    """Compare a general route, structured skills, and specialist arbitration on identical input."""
    cards = classify(brief, themes) if mode != "A" else []
    product = bool(re.search("商品|包装|壶|铭牌|产品|型号|毫升", brief))
    portrait = bool(re.search("角色|人物|讲解员|定妆|表情|模特", brief))
    fact = bool(re.search("实拍|原片|纪实|真实|找|查找|搜|拍摄", brief))
    owner = "商品实物" if product else "人物造型" if portrait else "场景空间"
    action = "search" if fact or product else "character" if portrait else "scene"
    notes = []
    if mode != "A":
        if "裁" in brief:
            action = "derive"
        if "合成" in brief or "叠加" in brief:
            action = "composite"
        if "转台" in brief:
            action = "turntable"
        if "超时" in brief:
            action = "reconcile"
        if "对比" in brief or "质检" in brief:
            action = "inspect"
    if mode == "C":
        rules = [
            ("回执超时|结果未知|未决", "reconcile", "保留已交件与上次请求，先查回执"),
            (
                "只支持|撤回|预算不足|外送受限|不准外送",
                "blocked",
                "保留已有材料，核对通道、费用及数据范围",
            ),
            ("纯纪实.*悬浮|无露天液态水.*湖泊", "conflict", "分开提交写实和创意两版"),
            ("说法相反|争议|同名外省|年份不同", "evidence", "并列证据，提交领域复核"),
            (
                "不含无人机|缺中间|只有低分辨率|只有地标内部|会切断",
                "shoot",
                "定向补采指定角度或缺失工序",
            ),
            ("更新包装|更换包装", "version", "保留旧引用，仅补新版相关图层"),
            ("定妆齐备|已有合格", "reuse", "按原套组顺序复用"),
            ("原址|包装局部|同名山峰", "search", "精确匹配版本和拍摄地点，外观相似只作线索"),
            (
                "合成|保护区|塔身不允许改动",
                "composite",
                "冻结主体，单独生成效果层，逐像素核对保护区",
            ),
        ]
        for pattern, decision, note in rules:
            if re.search(pattern, brief):
                action = decision
                notes.append(note)
                break
    return dict(
        operation=action,
        owner=owner if mode == "C" else "通用",
        skills=[c["name"] for c in cards],
        checks=[c["anchors"] for c in cards],
        reviewers=[c["reviewer"] for c in cards] if mode == "C" else [],
        notes=notes,
        truth="evidence" if fact else "design",
    )


def propose(brief, advice, a, hard):
    need_photo = hard.get("origin") == "photo" or hard.get("truth") == "verified"
    action = advice["operation"]
    content = a["content"] if a else {}
    refs = [
        i["renditionId"]
        for i in content.get("media", [])
        if not hard.get("role") or i["role"] == hard["role"]
    ]
    requested = strings(hard.get("requiredViews", []))
    if requested:
        refs = [
            i["renditionId"]
            for key in requested
            for i in content.get("media", [])
            if i["role"] == key
        ]
    if refs and action in ("search", "reuse", "version") and not hard.get("mustGenerate"):
        return [{"key": "reuse", "operation": "reuse", "inputs": refs[:48]}]
    if action == "version":
        return [{"key": "capture", "operation": "supplement", "reason": "packId"}]
    if action == "reuse" and not refs:
        return [{"key": "capture", "operation": "supplement", "reason": "source"}]
    if (
        refs
        and hard.get("role")
        and action not in ("derive", "composite", "inspect")
        and not hard.get("mustGenerate")
    ):
        return [{"key": "reuse", "operation": "reuse", "inputs": refs[:48]}]
    if action in ("blocked", "conflict", "reconcile", "evidence", "shoot"):
        return [{"key": "manual", "operation": "supplement", "reason": action}]
    if need_photo or action == "search" or (a and content["truth"] != "fiction"):
        return [{"key": "capture", "operation": "supplement", "reason": "request-shoot"}]
    params = {}
    if action == "scene":
        if advice["skills"]:
            # Generic futurism may modify a named location, e.g. a future farm.
            theme = advice["skills"][0]
            if theme == "科幻" and "乡村田园" in advice["skills"] and "科幻" not in brief:
                theme = "乡村田园"
            params["theme"] = THEMES[theme]["theme"]
        if "冬" in brief:
            params["season"] = "winter"
        elif "秋" in brief:
            params["season"] = "autumn"
        elif "春" in brief:
            params["season"] = "spring"
        params["times"] = (
            ["day", "night"]
            if re.search("昼夜|日夜|早晚", brief)
            else ["night" if "夜" in brief else "day"]
        )
        params["views"] = (
            ["front", "side", "reverse"]
            if re.search("多机位|三机位|3机位|三视|反打", brief)
            else ["three-quarter"]
        )
    if action == "character":
        if re.search("透明底|透明背景", brief):
            params["transparent"] = True
        if re.search("挥手|招手", brief):
            params["poses"] = ["wave"]
        if "蓝" in brief:
            params["outfit"] = "#215aa6"
        if "表情" in brief:
            params["expressions"] = ["smile", "neutral"]
    if requested and action in ("character", "scene"):
        params["views"] = requested
    if action == "composite":
        params["layers"] = [{"x": 0.3, "y": 0.25, "scale": 0.35} for _ in refs[1:6]]
    spec = abilities()["operations"][action]
    return [
        {"key": "main", "operation": action, "params": params, "inputs": refs[: spec["maxInputs"]]}
    ]


def production_list(brief, advice, asset, hard):
    """Decompose independent deliverables. Never split away a global constraint."""
    initial = propose(brief, advice, asset, hard)
    if (
        hard
        or advice["issues"]
        or advice["operation"]
        in (
            "blocked",
            "conflict",
            "reconcile",
            "evidence",
            "shoot",
            "version",
            "reuse",
            "derive",
            "composite",
            "turntable",
            "inspect",
        )
    ):
        return initial
    creative_space = re.search("科幻|虚构|原创|未来|创意|概念", brief) and re.search(
        "场景|空镜|背景|空间|空景|场站|机位", brief
    )
    if not creative_space:
        return initial
    items = []
    if advice["operation"] == "search":
        if not re.search("另做|另出|另要|同时|分别|另加|再做|另制", brief):
            return initial
        # Evidence is a separate request. A designed scene never fills this gap.
        items.extend(initial)
        advice["notes"].append("实拍支线独立补证。创意支线不能补足实拍要求。")
    if re.search("原创.{0,6}(人物|角色|讲解员)|虚构.{0,6}(人物|角色|讲解员)", brief):
        actor = propose(brief, {**advice, "operation": "character"}, None, {})[0]
        items.append({**actor, "key": "character"})
    elif advice["operation"] == "character":
        return initial
    scene = propose(brief, {**advice, "operation": "scene"}, None, {})[0]
    items.append({**scene, "key": "design"})
    views = scene["params"]["views"]
    if len(views) * len(scene["params"]["times"]) > 1:
        items.append(
            dict(
                key="continuity",
                operation="inspect",
                dependsOn=["design"],
                params={"requiredViews": views},
            )
        )
    return items


def plan(s, b, **_):
    purpose = s.purpose(b["purpose"])
    brief = string(b["brief"], 4000)
    hard = b.get("hardConstraints", {})
    require(
        isinstance(hard, dict)
        and set(hard)
        <= {
            "origin",
            "truth",
            "role",
            "lockedRegions",
            "skuId",
            "packId",
            "requiredViews",
            "excludePeople",
            "mustGenerate",
        }
    )
    require(
        not (
            hard.get("mustGenerate")
            and (hard.get("truth") == "verified" or hard.get("origin") == "photo")
        ),
        "TRUTH_CONFLICT",
        "不能同时要求生成图和实拍原件",
    )
    for flag in ("excludePeople", "mustGenerate"):
        require(flag not in hard or type(hard[flag]) is bool)
    require(
        hard.get("origin", "photo") == "photo" and hard.get("truth", "verified") == "verified",
        "UNKNOWN_CONSTRAINT",
        "实拍可指定 origin=photo，已核资料可指定 truth=verified",
    )
    advice = agenda(brief, themes=strings(b.get("themes", [])))
    a = s.find("asset", b["assetId"]) if b.get("assetId") else None
    require(
        a or not ({"skuId", "packId"} & hard.keys()),
        "SUBJECT_REQUIRED",
        "指定型号或包装时请先选择档案",
    )
    if a:
        require(a["status"] != "disabled", "DISABLED", "主体已停用", 409)
        if a["status"] == "published":
            require(
                not withdrawn(s, s.find("revision", a["revisionId"])),
                "WITHDRAWN",
                "此版已撤回，请先建立新草稿",
                409,
            )
        for attr in ("skuId", "packId"):
            require(
                attr not in hard or hard[attr] == a["content"].get("fields", {}).get(attr),
                "VARIANT_CONFLICT",
                "型号或包装不匹配",
            )
    advice = coordinate(s, b, a, advice, THEMES)
    outputs = b.get("outputs") or production_list(brief, advice, a, hard)
    if advice["issues"] and hard.get("truth") == "verified":
        require(False, "EVIDENCE_CONFLICT", "资料存在冲突，请先复核", 422, advice["issues"])
    if (
        not b.get("outputs")
        and hard.get("origin") == "photo"
        and outputs[0]["operation"] == "reuse"
    ):
        if any(s.find("media", rid)["origin"] != "photo" for rid in outputs[0]["inputs"]):
            outputs = [{"key": "capture", "operation": "supplement", "reason": "request-shoot"}]
    specs = abilities()
    items = []
    keys = set()
    for raw in seq(outputs, 24, 1):
        op = string(raw["operation"])
        key = string(raw["key"])
        deps = strings(raw.get("dependsOn", []))
        require(
            key not in keys and set(deps) <= keys, "DAG", "项目名须唯一，依赖必须先列出且不能成环"
        )
        keys.add(key)
        inputs = strings(raw.get("inputs", []))
        params = raw.get("params", {})
        require(isinstance(params, dict) and len(canonical(params)) <= 65536)
        issues = []
        if op == "supplement":
            issues.append(
                gap("SUPPLEMENT_REQUIRED", raw.get("reason", "request-evidence"), "request-shoot")
            )
        else:
            require(op in specs["operations"], "UNKNOWN_OPERATION", "工序不存在")
            spec = specs["operations"][op]
            if not spec["minInputs"] <= len(inputs) <= spec["maxInputs"] and not deps:
                issues.append(gap("INPUT_COUNT", key, "add-media"))
            if spec.get("configured") is False:
                issues.append(gap("MODEL_NOT_CONFIGURED", op, "configure-local"))
            if hard.get("mustGenerate"):
                require(
                    op
                    in (
                        "scene",
                        "character",
                        "diffusion",
                        "turntable",
                        "model3d",
                        "pose",
                        "inspect",
                        "retarget",
                    ),
                    "GENERATE_REQUIRED",
                )
            if hard.get("origin") == "photo" or hard.get("truth") == "verified":
                require(
                    op in ("external-search", "inspect", "reuse", "keyframes"),
                    "TRUTH_CONFLICT",
                    "实拍要求不能通过生成或合成满足",
                )
            require(
                not (
                    hard.get("excludePeople")
                    and (
                        op in ("character", "pose", "retarget")
                        or params.get("model") == "character"
                    )
                ),
                "CONFLICT",
                "空景和人物约束冲突",
            )
            if op == "composite" and not params.get("layers"):
                issues.append(gap("MISSING_LAYERS", key, "place-layers"))
            if op in ("derive", "composite") and "lockedRegions" in hard:
                params["protect"] = hard["lockedRegions"]
            if op == "external-search":
                require(params.get("source") in ("commons", "openverse", "nasa"))
                string(params["query"], 80)
                require(
                    params.get("publicQuery") is True,
                    "PUBLIC_TERM",
                    "只向外部发送已选定的公开查询词",
                    403,
                )
                integer(params.get("limit", 5), 1, 20)
        refs = [s.find("media", mid) for mid in inputs]
        if op == "reuse" and hard.get("origin") == "photo":
            require(
                not deps and all(m["origin"] == "photo" and not m["synthetic"] for m in refs),
                "NOT_PHOTO",
                "要求原片",
            )
        if op == "reuse" and (
            hard.get("truth") == "verified" or {"skuId", "packId", "role"} & hard.keys()
        ):
            require(a and not deps, "SUBJECT_REQUIRED", "复用需指定对应档案及其原件")
            if hard.get("truth") == "verified":
                require(
                    a["status"] == "published" and a["content"]["truth"] == "verified",
                    "UNVERIFIED",
                    "需指定已核实的发布版",
                )
            available = {
                i["renditionId"]
                for i in a["content"].get("media", [])
                if "role" not in hard or hard["role"] == i["role"]
            }
            require(set(inputs) <= available, "VARIANT_CONFLICT", "复用原件与当前档案或用途不符")
        owner = {
            "retarget": "人物造型",
            "character": "人物造型",
            "pose": "人物造型",
            "motion": "人物造型",
            "scene": "场景空间",
            "model3d": "场景空间",
            "derive": "商品实物",
            "turntable": "商品实物",
        }.get(op, advice["owner"])
        if hard.get("requiredViews"):
            views = strings(hard["requiredViews"], 1)
            actual = params.get(
                "views", specs["operations"].get(op, {}).get("example", {}).get("views", [])
            )
            if op == "reuse" and a:
                actual = [
                    r["role"] for r in a["content"].get("media", []) if r["renditionId"] in inputs
                ]
            if op in ("scene", "character", "reuse") and set(views) - set(actual):
                issues.extend(gap("MISSING_VIEW", v, "add-media") for v in views if v not in actual)
        item = dict(
            key=key,
            operation=op,
            params=params,
            inputs=inputs,
            dependsOn=deps,
            owner=owner,
            skills=advice["skills"],
            gaps=issues,
            inputHashes=[m["sha256"] for m in refs],
            capMinor=specs["rates"].get(op, 0),
        )
        items.append(item)
    require(
        sum(i["operation"] == "external-search" for i in items) <= 6,
        "SEARCH_LIMIT",
        "每单最多两轮，每轮至多三个公开查询",
    )
    core = dict(
        brief=brief,
        purpose=purpose,
        assetId=b.get("assetId"),
        assetHash=a["hash"] if a else None,
        items=items,
        advice=advice,
        hardConstraints=hard,
        version=VERSION,
        currency="CNY",
        capMinor=sum(i["capMinor"] for i in items),
        gaps=[g for i in items for g in i["gaps"]],
    )
    pid = uid("plan")
    record = s.add(
        "plan",
        pid,
        {**core, "planId": pid, "planHash": digest(core), "actor": s.actor, "createdAt": now()},
    )
    if a:
        s.link(pid, a["assetId"], "subject")
    return record
