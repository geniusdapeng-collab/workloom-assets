"""Reference consumers. Only the HTTP client can contact Assets."""

import base64
import html
import json
import sqlite3

from .client import cache_file, private_directory, retry_key
from .core import canonical, digest, integer, require, string

SCHEMA = """
CREATE TABLE IF NOT EXISTS project (
 space TEXT, project TEXT, mode TEXT, contract TEXT, legacy_hash TEXT,
 PRIMARY KEY(space,project));
CREATE TABLE IF NOT EXISTS project_asset_ref (
 space TEXT, project TEXT, shot TEXT, generation INTEGER, intent_hash TEXT,
 bundle TEXT, PRIMARY KEY(space,project,shot,generation));
CREATE TABLE IF NOT EXISTS shot_asset_binding (
 space TEXT, project TEXT, shot TEXT, generation INTEGER, ordinal INTEGER, role TEXT,
 package TEXT, rendition TEXT, sha256 TEXT, decision TEXT,
 PRIMARY KEY(space,project,shot,generation,ordinal,decision));
"""
CHANNELS = {
    "edit-portrait": dict(kinds=["character"], maxInputs=10, multiSubject=False),
    "edit-character-background": dict(kinds=["character", "scene"], maxInputs=9, multiSubject=True),
    "local-layered": dict(
        kinds=["character", "scene", "product"],
        maxInputs=9,
        multiSubject=True,
        mime=["image/png", "image/jpeg", "image/webp"],
        maxBytes=64 * 1024**2,
    ),
}


def purchase(client, body, key):
    retry_key(key)
    resolution = client.call("resolve", body, key + ".resolve")
    require(
        resolution["status"] != "blocked"
        and all(not i["required"] or not i["gaps"] for i in resolution["items"]),
        "UNRESOLVED",
        "缺少必要输入或通道不兼容",
        422,
        resolution,
    )
    return client.call("packages", {"resolveId": resolution["resolveId"]}, key + ".pkg")


class EditSource:
    """Project source switch with explicit new generations. It never submits a video."""

    def __init__(self, client, folder, project, mode="assets", legacy=None, namespace=None):
        require(mode in ("assets", "legacy", "shadow"))
        self.root = private_directory(folder)
        self.project = string(project)
        self.client = client
        if mode in ("legacy", "shadow"):
            require(isinstance(legacy, dict), "LEGACY_RECORD", "请提供旧项目的镜头记录")
        if mode == "legacy":
            require(
                namespace and legacy is not None, "LEGACY_NAMESPACE", "旧单需要原工作区和旧记录"
            )
            self.space = string(namespace)
        else:
            me = client.call("me")
            self.space = digest([me["tenant"], me["workspace"], me["consumer"], me["actor"]])
        self.mode = mode
        self.legacy = json.loads(canonical(legacy))
        db_path = self.root / "bindings.db"
        require(not db_path.is_symlink(), "PRIVATE_PATH", "绑定记录不能使用符号链接")
        self.db = sqlite3.connect(db_path, timeout=15)
        self.db.executescript(SCHEMA)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO project VALUES (?,?,?,?,?)",
                (self.space, self.project, mode, "asset.package/v1", digest(self.legacy)),
            )
            row = self.db.execute(
                "SELECT mode,legacy_hash FROM project WHERE space=? AND project=?",
                (self.space, self.project),
            ).fetchone()
        if row != (mode, digest(self.legacy)):
            self.db.close()
            require(False, "FROZEN_PROJECT", "已锁定的项目不能切换来源", 409)

    def shot(self, shot, items, channel, action, generation=1):
        shot = string(shot)
        if self.mode in ("legacy", "shadow"):
            require(shot in self.legacy, "LEGACY_RECORD", "缺少旧镜头记录")
            original = json.loads(canonical(self.legacy[shot]))
        if self.mode == "legacy":
            return original
        require(channel in CHANNELS, "UNKNOWN_CHANNEL", "尚未验证此通道")
        body = dict(
            items=items,
            contextRef=self.project,
            channel=channel,
            purpose="edit.reference",
            capabilities=CHANNELS[channel],
        )
        if self.mode == "shadow":
            current = self.client.call("resolve", body)
            actual = [m["sha256"] for it in current["items"] for m in it["candidates"]]
            return {
                "legacy": original,
                "resolution": current,
                "sameBytes": current["status"] == "ready"
                and bool(actual)
                and actual == original.get("hashes", []),
            }
        key = (self.space, self.project, shot, integer(generation, 1))
        request = digest(body)
        order = digest([key, request])
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT intent_hash,bundle FROM project_asset_ref WHERE space=? AND project=? AND shot=? AND generation=?",
                key,
            ).fetchone()
            if row:
                require(row[0] == request, "LOCKED", "修改引用需要新制作轮次", 409)
                pkg = json.loads(row[1])
            else:
                pkg = purchase(self.client, body, order)
                self.db.execute(
                    "INSERT INTO project_asset_ref VALUES (?,?,?,?,?,?)",
                    (*key, request, canonical(pkg)),
                )
        cache = private_directory(self.root / self.space)
        manifest, decision, files = self.client.fetch(
            pkg,
            order,
            action,
            None,
            context={"purpose": body["purpose"], "contextRef": self.project, "channel": channel},
        )
        kinds = [i["kind"] for i in manifest["items"] for _ in i["candidates"]]
        if channel == "edit-character-background":
            require(
                kinds.count("scene") <= 1 and ("scene" not in kinds or kinds[-1] == "scene"),
                "ORDER",
                "末张才可作为场景",
            )
        bindings = []
        with self.db:
            for n, (m, data) in enumerate(files):
                path = cache_file(cache, m["sha256"], data)
                self.db.execute(
                    "INSERT INTO shot_asset_binding VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        *key,
                        n,
                        m["role"],
                        pkg["packageId"],
                        m["renditionId"],
                        m["sha256"],
                        decision["decisionId"],
                    ),
                )
                bindings.append({**m, "kind": kinds[n], "ordinal": n, "localPath": str(path)})
        self.client.call(
            "usages",
            dict(
                decisionId=decision["decisionId"],
                stage="edit.locked",
                resultHash=digest([m["sha256"] for m in bindings]),
            ),
        )
        return {
            "packageId": pkg["packageId"],
            "manifestHash": pkg["manifestHash"],
            "bindings": bindings,
            "decisionId": decision["decisionId"],
            "items": manifest["items"],
            "actionHash": digest(action),
        }


def catalog_page(client, project, item, key):
    body = dict(contextRef=project, purpose="catalog.internal-preview", items=[item])
    pkg = purchase(client, body, key)
    manifest, decision, files = client.fetch(
        pkg,
        key,
        body,
        None,
        context={"purpose": body["purpose"], "contextRef": string(project), "channel": "internal"},
    )
    row = manifest["items"][0]
    require(
        row["kind"] == "product"
        and all(m["mime"] in ("image/png", "image/webp", "image/jpeg") for m, _ in files)
    )

    def esc(x):
        return html.escape(str(x))

    title = esc(row["name"])
    pictures = "".join(
        f'<img alt="{esc(m["role"])}" src="data:{m["mime"]};base64,{base64.b64encode(data).decode()}">'
        for m, data in files
    )
    facts = "".join(
        f"<dt>{esc(c['field'])}</dt><dd>{esc(c['value'])} {esc(c['unit'] or '')} · {esc(c['locator'])}</dd>"
        for c in row["claims"]
    )
    page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>{title}</title><style>body{{background:#f6f4ed;color:#203631;max-width:48rem;margin:6vh auto;
    padding:1.6rem;font:17px/1.6 system-ui}}img{{width:min(100%,24rem);border-radius:20px}}dt{{font-weight:700}}
    dd{{margin:0 0 1rem}}small{{overflow-wrap:anywhere}}</style><main><small>商品详情 · 内部预览</small>
    <h1>{title}</h1>{pictures}<dl>{facts}</dl><small>版本 {esc(row["revisionId"])}</small></main></html>"""
    receipt = client.call(
        "usages",
        dict(
            decisionId=decision["decisionId"],
            stage="catalog.preview",
            resultHash=digest(page.encode()),
        ),
    )
    return page, receipt
