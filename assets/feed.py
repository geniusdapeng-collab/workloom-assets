"""Single-run, staff-only access notifications. Never an authorization source."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing

import httpx

from .client import Client, private_directory
from .core import Problem, digest, integer, require, string

MAX_ID = 2**63 - 1
ACTIONS = {
    "POST grants/{id}/revoke": "grant.revoked",
    "POST revisions/{id}/withdraw": "revision.withdrawn",
    "POST assets/{id}/disable": "asset.disabled",
    "POST identities/{id}/disable": "identity.disabled",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS progress (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), cursor INTEGER NOT NULL);
INSERT OR IGNORE INTO progress VALUES (1,0);
CREATE TABLE IF NOT EXISTS seen (
 event INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending (
 event INTEGER PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, recorded TEXT NOT NULL);
"""


def scope(client):
    me = client.call("me")
    require(
        me["role"] in ("admin", "editor", "rights", "reviewer"),
        "FORBIDDEN",
        "事件仅供工作区员工身份使用",
        403,
    )
    fields = ("publicKey", "tenant", "workspace", "actor", "consumer")
    return digest([str(client.http.base_url), *(string(me[k]) for k in fields)])


def cursor(db):
    return integer(
        db.execute("SELECT cursor FROM progress WHERE singleton=1").fetchone()[0], 0, MAX_ID
    )


def ingest(db, page, start, limit):
    """One atomic checkpoint. IDs are sparse, so never guess progress by row count."""
    require(isinstance(page, dict), "FEED_PAGE")
    items = page.get("items")
    require(isinstance(items, list) and len(items) <= limit, "FEED_PAGE")
    end = integer(page.get("nextCursor"), 0, MAX_ID)
    latest, added = 0, 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in items:
            require(isinstance(row, dict), "FEED_EVENT")
            event = integer(row.get("eventId"), 1, MAX_ID)
            action = string(row.get("action"))
            target = string(row.get("target"), 1024)
            recorded = string(row.get("recorded"))
            latest = max(latest, event)
            signature = digest(row)
            previous = db.execute("SELECT fingerprint FROM seen WHERE event=?", (event,)).fetchone()
            if previous:
                require(previous[0] == signature, "EVENT_CONFLICT", "同一事件内容不一致", 409)
                continue
            db.execute("INSERT INTO seen VALUES (?,?)", (event, signature))
            added += 1
            if action in ACTIONS:
                db.execute(
                    "INSERT INTO pending VALUES (?,?,?,?)",
                    (event, ACTIONS[action], target, recorded),
                )
        require(end == (latest if items else start), "FEED_CURSOR", "事件页游标不一致")
        db.execute("UPDATE progress SET cursor=max(cursor,?) WHERE singleton=1", (end,))
    return max(start, end), added


def pull(client, folder, *, limit=100, pages=25, from_cursor=None, emit=None):
    """Return a bounded notification batch. A failed emit leaves the batch pending."""
    integer(limit, 1, 100)
    integer(pages, 1, 1000)
    stream = scope(client)
    path = private_directory(folder) / (stream + ".sqlite")
    require(not path.is_symlink(), "PRIVATE_PATH", "事件文件不能使用符号链接")
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.executescript(SCHEMA)
        start = cursor(db)
        scan = start if from_cursor is None else integer(from_cursor, 0, start)
        added = 0
        caught_up = False
        for n in range(1, pages + 1):
            response = client.http.get("/v1/events", params={"cursor": scan, "limit": limit})
            if not response.is_success:
                raise Problem(response.status_code, f"HTTP_{response.status_code}", "事件拉取失败")
            page = response.json()
            before = scan
            scan, count = ingest(db, page, before, limit)
            added += count
            if not page["items"]:
                caught_up = True
                break
            if scan == before:
                # A delayed duplicate page cannot prove that the upstream is exhausted.
                break

        require(scope(client) == stream, "FEED_SCOPE", "员工身份或服务端已更换，请重新拉取", 403)
        with db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT event,kind,target,recorded FROM pending ORDER BY event LIMIT 101"
            ).fetchall()
            notices = [dict(eventId=e, kind=k, target=t, recorded=at) for e, k, t, at in rows[:100]]
            result = dict(
                stream=stream,
                cursor=cursor(db),
                scanCursor=scan,
                pages=n,
                added=added,
                caughtUp=caught_up,
                moreNotices=len(rows) > 100,
                notices=notices,
            )
            if emit is not None:
                emit(result)
            db.executemany("DELETE FROM pending WHERE event=?", [(r[0],) for r in rows[:100]])
        return result


def output(result):
    print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="单次接收当前工作区的停用、撤权和撤版通知")
    parser.add_argument("--directory", required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--pages", type=int, default=25)
    parser.add_argument("--from-cursor", type=int)
    args = parser.parse_args()
    try:
        client = Client()
        with closing(client.http):
            pull(
                client,
                args.directory,
                limit=args.limit,
                pages=args.pages,
                from_cursor=args.from_cursor,
                emit=output,
            )
    except (
        Problem,
        KeyError,
        TypeError,
        ValueError,
        OSError,
        sqlite3.Error,
        httpx.HTTPError,
        RecursionError,
    ) as exc:
        # Never echo HTTP bodies, credentials, or local paths.
        code = exc.code if isinstance(exc, Problem) else type(exc).__name__
        print(json.dumps({"error": code}), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
