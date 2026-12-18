"""Transactional, tenant-scoped document and relationship store."""

import hashlib
import json
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool


class Problem(Exception):
    def __init__(self, status, code, message, issues=()):
        self.status, self.code, self.message, self.issues = status, code, message, issues
        super().__init__(message)


def require(
    ok, code="INVALID_INPUT", message="请检查必填字段、类型和取值范围", status=422, issues=()
):
    if not ok:
        raise Problem(status, code, message, issues)


def string(value, limit=160):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and "\x00" not in value)
    return value.strip()


def seq(values, maximum=100, minimum=0):
    require(isinstance(values, list) and minimum <= len(values) <= maximum)
    return values


def strings(values, minimum=0):
    return [string(v) for v in seq(values, minimum=minimum)]


def integer(value, low=0, high=10**9):
    require(type(value) is int and low <= value <= high)
    return value


def uid(prefix):
    return prefix + "_" + secrets.token_hex(12)


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(obj):
    return hashlib.sha256(obj if isinstance(obj, bytes) else canonical(obj)).hexdigest()


def now(seconds=0):
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def future(iso, seconds=0):
    dt = datetime.fromisoformat(string(iso))
    require(dt.tzinfo is not None, "TIMEZONE_REQUIRED", "时间必须含时区")
    return dt > datetime.now(UTC) + timedelta(seconds=seconds)


def storage():
    return Path(os.getenv("ASSETS_HOME", ".local")).resolve()


def migrate(dsn, runtime):
    from .discovery import index

    with psycopg.connect(dsn) as db:
        require(db.info.user != runtime, "SEPARATE_ROLE_REQUIRED", "数据库所有者与应用账号须分离")
        role = sql.Identifier(runtime)
        db.execute(Path(__file__).with_name("schema.sql").read_text())
        index.migrate(db, runtime)
        for grant in [
            "EXECUTE ON FUNCTION authenticate(text)",
            "SELECT, INSERT, UPDATE(enabled) ON principal",
            "SELECT, INSERT, UPDATE(body) ON entity",
            "SELECT, INSERT ON outbox, edge, replay",
        ]:
            db.execute(sql.SQL("GRANT " + grant + " TO {}").format(role))


def bootstrap(dsn, tenant, workspace, actor, token):
    require(len(token) >= 32)
    with psycopg.connect(dsn) as db:
        db.execute(
            "INSERT INTO principal(digest,tenant,workspace,actor,consumer,role,purposes) VALUES(%s,%s,%s,%s,'studio','admin',ARRAY['*'])",
            (digest(token.encode()), string(tenant), string(workspace), string(actor)),
        )


def connect():
    pool = ConnectionPool(
        os.environ["ASSETS_DATABASE_URL"],
        min_size=1,
        max_size=24,
        timeout=6,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    pool.open(wait=True, timeout=12)
    with pool.connection() as c:
        row = c.execute("""SELECT rolsuper OR rolbypassrls OR rolcreaterole OR
            pg_has_role(current_user,relowner,'MEMBER') AS unsafe
            FROM pg_roles,pg_class WHERE rolname=current_user AND pg_class.oid='entity'::regclass""").fetchone()
        require(
            row and not row["unsafe"], "UNSAFE_DATABASE_ROLE", "不能以数据库所有者或特权角色运行"
        )
    return pool


def identify(c, token):
    row = c.execute("SELECT * FROM authenticate(%s)", (digest(token.encode()),)).fetchone()
    require(row, "UNAUTHENTICATED", "访问令牌无效或已过期", 401)
    return row


class Store:
    def __init__(self, c, user):
        self.c, self.user, self.actor = c, user, user["actor"]
        self.staff = user["role"] in ("admin", "editor", "rights", "reviewer")
        self.scope = [user["tenant"], user["workspace"]]
        c.execute(
            "SELECT set_config('app.tenant',%s,true),set_config('app.workspace',%s,true)",
            self.scope,
        )

    def allow(self, *roles):
        require(self.user["role"] in ("admin", *roles), "FORBIDDEN", "当前身份无此操作权限", 403)

    def purpose(self, p):
        require(
            string(p) != "*" and (p in self.user["purposes"] or "*" in self.user["purposes"]),
            "PURPOSE_DENIED",
            "该应用未开通此用途",
            403,
        )
        return p

    def lock(self, *parts):
        self.c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (digest([self.scope, *parts]),)
        )

    def prefetch(self, ids):
        """Request-local resolution cache. Never cache identity, grant or decision checks."""
        if not ids:
            return {}
        rows = self.c.execute(
            "SELECT kind,id,body FROM entity WHERE id=ANY(%s) AND kind IN ('asset','revision','media')",
            (list(ids),),
        )
        if not hasattr(self, "_prefetched"):
            self._prefetched = {}
        result = {}
        for row in rows:
            self._prefetched[(row["kind"], row["id"])] = row["body"]
            result[row["id"]] = row["body"]
        return result

    def find(self, kind, key, lock=False, optional=False):
        if not lock and (kind, key) in getattr(self, "_prefetched", {}):
            return self._prefetched[(kind, key)]
        row = self.c.execute(
            "SELECT body FROM entity WHERE kind=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
            (kind, string(key)),
        ).fetchone()
        require(row or optional, "NOT_FOUND", "未找到可见记录", 404)
        return row["body"] if row else None

    def query(self, kind, where="TRUE", args=(), limit=100, offset=0, locking=""):
        # where and locking are private SQL fragments. All client values go into args.
        rows = self.c.execute(
            "SELECT body FROM entity WHERE kind=%s AND "
            + where
            + " ORDER BY serial DESC LIMIT %s OFFSET %s "
            + locking,
            (kind, *args, limit, offset),
        )
        return [r["body"] for r in rows]

    def page(self, kind, q, where="TRUE", args=()):
        n = integer(int(q.get("limit", 50)), 1, 100)
        start = integer(int(q.get("cursor", 0)))
        items = self.query(kind, where, args, n + 1, start)
        return {"items": items[:n], "nextCursor": start + n if len(items) > n else None}

    def add(self, kind, key, body):
        self.c.execute(
            "INSERT INTO entity(kind,id,body) VALUES(%s,%s,%s)", (kind, key, Jsonb(body))
        )
        return body

    def save(self, kind, key, body):
        cur = self.c.execute(
            "UPDATE entity SET body=%s WHERE kind=%s AND id=%s", (Jsonb(body), kind, key)
        )
        require(cur.rowcount == 1, "WRITE_CONFLICT", "记录已改变", 409)
        return body

    def link(self, src, dst, relation):
        self.c.execute(
            "INSERT INTO edge(src,dst,relation) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (src, dst, relation),
        )

    def event(self, action, target, **detail):
        # Commit-ordered cursors within each workspace, including worker completions.
        self.lock("events")
        self.c.execute(
            "INSERT INTO outbox(actor,action,target,detail) VALUES(%s,%s,%s,%s)",
            (self.actor, action, target, Jsonb(detail)),
        )

    def replay(self, key, request_hash):
        require(
            re.fullmatch(r"[a-zA-Z0-9._:-]{1,150}", key or ""),
            "KEY_REQUIRED",
            "请提供 Idempotency-Key",
            400,
        )
        self.lock("request", self.actor, key)
        existing = self.c.execute(
            "SELECT * FROM replay WHERE actor=%s AND key=%s", (self.actor, key)
        ).fetchone()
        if existing:
            require(
                request_hash == existing["request_hash"],
                "KEY_CONFLICT",
                "幂等键绑定了另一请求",
                409,
            )
            return existing["response"]

    def remember(self, key, request_hash, result):
        self.c.execute(
            "INSERT INTO replay(actor,key,request_hash,response) VALUES(%s,%s,%s,%s)",
            (self.actor, key, request_hash, Jsonb(result)),
        )
