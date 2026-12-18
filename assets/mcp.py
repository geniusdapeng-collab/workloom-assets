"""MCP stdio bridge. Only the fixed endpoint map is callable."""

import json
import re
import sys

import httpx

from .client import Client, retry_key
from .core import Problem, require

PROTOCOL = "2025-11-25"
# name -> HTTP path, role scope, inputs, effect
TOOLS = {
    "search_assets": ("search", "*", ["purpose"], "检索可见图片，支持 text、must 和内部参考图"),
    "resolve_assets": (
        "resolve",
        "*",
        ["purpose", "contextRef", "items"],
        "按用途检查版本和缺件，不执行生产",
    ),
    "inspect_revision": (
        "assets/{assetId}/revisions/{revisionId}",
        "staff",
        ["assetId", "revisionId"],
        "读取固定版本的摘要",
    ),
    "get_job": ("jobs/{jobId}", "staff", ["jobId"], "读取进度与制作回执"),
    "plan_production": ("plans", "editor", ["purpose", "brief"], "制定制作计划，不执行"),
    "request_build": ("jobs", "editor", ["planId", "planHash", "key"], "按计划和原幂等键申请制作"),
    "request_supplement": (
        "supplements",
        "*",
        ["assetId", "purpose", "contextRef", "note", "key"],
        "提交指定项目的补件申请",
    ),
    "prepare_package": ("packages", "*", ["resolveId", "key"], "准备有限用途的签名包"),
    "review_draft": (
        "reviews",
        "reviewer",
        ["draftId", "hash", "decision", "purposes", "checks", "note", "key"],
        "复核内容，真实资料需独立审核人",
    ),
}
READ = {"get_job", "inspect_revision"}
ARRAY = {"items", "purposes", "checks", "selectedItems", "outputs", "themes"}
OPTIONAL = {
    "search_assets": [
        "text",
        "reference",
        "intent",
        "must",
        "prefer",
        "scope",
        "limit",
        "contextRef",
    ],
    "resolve_assets": ["provider", "region", "channel", "capabilities"],
    "plan_production": ["assetId", "themes", "outputs", "hardConstraints"],
    "request_build": ["selectedItems", "budgetRef"],
    "request_supplement": ["revisionId", "role"],
}


def visible(role):
    return {
        name
        for name, (_, scope, _, _) in TOOLS.items()
        if role == "admin"
        or scope in ("*", role)
        or scope == "staff"
        and role in ("editor", "reviewer", "rights")
    }


def spec(name):
    _, _, required, description = TOOLS[name]
    props = {}
    for k in required + OPTIONAL.get(name, []):
        typ = (
            "integer"
            if k == "limit"
            else "array"
            if k in ARRAY
            else "object"
            if k in ("must", "prefer", "reference", "capabilities", "hardConstraints")
            else "string"
        )
        props[k] = {"type": typ}
        if typ == "array":
            props[k]["items"] = {"type": "object" if k in ("items", "outputs") else "string"}
    return dict(
        name=name,
        description=description,
        inputSchema={
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
    )


def compact(record):
    if isinstance(record, list):
        return [compact(x) for x in record]
    if isinstance(record, dict):
        return {
            k: compact(v)
            for k, v in record.items()
            if k
            not in (
                "analysis",
                "metadata",
                "source",
                "sourceId",
                "canonical",
                "signature",
                "sourceHash",
                "evidenceRef",
                "parents",
                "locator",
                "params",
                "report",
                "content",
                "grantIds",
                "inputs",
            )
        }
    return record


def dispatch(client, method, p):
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "workloom-assets", "version": "0.1.0"},
        }
    if method == "ping":
        return {}
    allowed = visible(client.call("me")["role"])
    if method == "tools/list":
        return {"tools": [spec(n) for n in sorted(allowed)]}
    require(method == "tools/call", "METHOD")
    name = p["name"]
    require(name in allowed, "NO_TOOL")
    require(isinstance(p.get("arguments"), dict))
    args = p["arguments"].copy()
    path, _, required, _ = TOOLS[name]
    properties = spec(name)["inputSchema"]["properties"]
    require(set(required) <= set(args) <= set(properties))
    types = {"string": str, "integer": int, "array": list, "object": dict}
    for field, value in args.items():
        prop = properties[field]
        require(type(value) is types[prop["type"]])
        if prop["type"] == "array":
            require(all(type(item) is types[prop["items"]["type"]] for item in value))
    key = retry_key(args.pop("key")) if "key" in required else None
    if name in READ:
        require(all(re.fullmatch(r"[a-zA-Z0-9_-]+", value) for value in args.values()))
        path = path.format(**args)
    try:
        result = compact(client.call(path, None if name in READ else args, key))
        return {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "structuredContent": result,
            "isError": False,
        }
    except Problem as exc:
        return {"content": [{"type": "text", "text": exc.code}], "isError": True}


def handle(client, line):
    identifier = None
    try:
        msg = json.loads(line)
        require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0", "INVALID_REQUEST")
        if "id" not in msg:
            return None
        require(
            type(msg["id"]) in (str, int) and isinstance(msg.get("method"), str), "INVALID_REQUEST"
        )
        identifier = msg["id"]
        require(isinstance(msg.get("params", {}), dict))
        result = dispatch(client, msg["method"], msg.get("params", {}))
        return {"jsonrpc": "2.0", "id": identifier, "result": result}
    except (ValueError, TypeError, Problem, KeyError, RecursionError, httpx.HTTPError) as exc:
        code = (
            -32700
            if isinstance(exc, json.JSONDecodeError)
            else {"METHOD": -32601, "INVALID_REQUEST": -32600}.get(getattr(exc, "code", ""), -32602)
        )
        return {
            "jsonrpc": "2.0",
            "id": identifier,
            "error": {"code": code, "message": getattr(exc, "code", type(exc).__name__)},
        }


if __name__ == "__main__":
    client = Client()
    try:
        for line in sys.stdin:
            response = handle(client, line)
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        client.http.close()
