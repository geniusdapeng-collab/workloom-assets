"""Generate original, visibly fictional demonstration material locally."""

from . import catalog, studio
from .core import Store, connect, identify
from .media import store_media


def demo(token):
    with connect() as pool, pool.connection() as conn:
        s = Store(conn, identify(conn, token))
        if s.query("asset", limit=1):
            return
        for name, kind, op, params, fields, themes in [
            (
                "云岭 · 未来农场",
                "scene",
                "scene",
                dict(theme="rural", views=["three-quarter", "reverse"], times=["day", "night"]),
                {"spaceId": "farm"},
                ["乡村田园", "科幻"],
            ),
            (
                "阿蓝 · 工装造型",
                "character",
                "character",
                dict(views=["front", "side", "back"]),
                {"lookId": "blue"},
                [],
            ),
            (
                "雾蓝手冲壶 · 概念款",
                "product",
                "turntable",
                dict(model="kettle", frames=6),
                {"skuId": "kettle-demo", "packId": "concept"},
                [],
            ),
            (
                "环岛观测站 · 夜",
                "scene",
                "scene",
                dict(theme="sci-fi", times=["night"], views=["front"]),
                {"spaceId": "station"},
                ["科幻"],
            ),
        ]:
            links = []
            for item in studio.run(op, params, []):
                m = store_media(
                    s,
                    item["data"],
                    item["mime"],
                    "generated",
                    item["role"],
                    "local demo",
                    item["meta"],
                )
                links.append(
                    dict(
                        role=m["role"], renditionId=m["renditionId"], time=item["meta"].get("time")
                    )
                )
            a = catalog.create(
                s,
                {
                    "name": name,
                    "kind": kind,
                    "content": dict(truth="fiction", fields=fields, themes=themes, media=links),
                },
            )
            s.event("demo.created", a["assetId"])
