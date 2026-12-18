"""Cold backups for assets.local. Only ever restore to a new, private home."""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from assets import catalog
from assets.core import Store, canonical, digest, now, uid
from assets.local import cluster, pg

VERSION = "workloom.cold/1"
# Trusted table names and stable ordering. Never execute SQL from the snapshot.
TABLES = {
    "principal": "tenant,workspace,actor",
    "entity": "serial",
    "edge": "tenant,workspace,src,dst,relation",
    "outbox": "seq",
    "replay": "tenant,workspace,actor,key",
    "visual_state": "tenant,workspace",
    "visual_feature": "tenant,workspace,generation,rendition",
    "visual_term": "tenant,workspace,generation,term,rendition",
}
HEX = re.compile("[a-f0-9]{64}")
CHUNK = 1 << 20


class Invalid(Exception):
    """A recovery condition that can be safely reported to an operator."""


def check(ok, reason):
    if not ok:
        raise Invalid(reason)


def private(path):
    p = Path(path)
    check(
        not p.is_symlink()
        and p.is_dir()
        and p.stat().st_uid == os.getuid()
        and p.stat().st_mode & 0o077 == 0,
        "需要当前用户独占的私有目录",
    )
    return p.resolve()


def regular(path):
    check(path.is_file() and not path.is_symlink(), "缺少必要文件或存在符号链接")
    return path


@contextmanager
def staging(destination, *sources):
    target = Path(destination)
    path = target.resolve()
    check(not target.is_symlink() and not target.exists(), "目标目录已经存在，禁止覆盖")
    check(
        all(not path.is_relative_to(source.resolve()) for source in sources),
        "目标必须位于源目录之外",
    )
    with tempfile.TemporaryDirectory(prefix=".assets-stage-", dir=path.parent) as tmp:
        root = Path(tmp) / "output"
        root.mkdir(mode=0o700)
        yield root
        check(not target.is_symlink() and not target.exists(), "目标已被并发占用")
        root.rename(path)


@contextmanager
def reader(home):
    """Do not call cluster() here: it bootstraps or migrates the source."""
    db = private(home / "pg")
    regular(db / "PG_VERSION")
    check(not (db / "postmaster.pid").exists(), "请先停止本机服务和后台作业进程")
    with tempfile.TemporaryDirectory(prefix="assets-read-", dir="/tmp") as sock:
        options = f"-c listen_addresses='' -k {sock} -c unix_socket_permissions=0700 -c default_transaction_read_only=on"
        pg("pg_ctl", "-D", db, "-l", Path(sock) / "database.log", "-o", options, "-w", "start")
        try:
            with psycopg.connect(
                user="owner", dbname="postgres", host=sock, row_factory=dict_row
            ) as c:
                c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                yield c
        finally:
            pg("pg_ctl", "-D", db, "-w", "-m", "fast", "stop")


def stamp(conn):
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL datestyle='ISO,YMD'")
    tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
    check({t["tablename"] for t in tables} == TABLES.keys(), "业务表结构不兼容，拒绝遗漏")
    fields = conn.execute("""SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod) AS dtype
        FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
        WHERE c.relnamespace='public'::regnamespace AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY c.relname,a.attnum""").fetchall()
    native = any(f["attname"] == "embedding" and f["dtype"].startswith("vector") for f in fields)
    return {"layout": digest(fields), "vector": "required" if native else "off"}


def write(path, data):
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)


def measure(path):
    with regular(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def export(c, name, file=None):
    order = TABLES[name]
    command = sql.SQL("COPY (SELECT * FROM {} ORDER BY {}) TO STDOUT").format(
        sql.Identifier(name), sql.SQL(order)
    )
    sha = hashlib.sha256()
    rows = 0
    with c.cursor() as cur, cur.copy(command) as source:
        for block in source:
            sha.update(block)
            rows += bytes(block).count(b"\n")
            if file is not None:
                file.write(block)
    return {"sha256": sha.hexdigest(), "rows": rows}


def load(c, path, table, expected):
    sha = hashlib.sha256()
    rows = 0
    with (
        regular(path).open("rb") as f,
        c.cursor() as cur,
        cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as dest,
    ):
        while buf := f.read(CHUNK):
            sha.update(buf)
            rows += buf.count(b"\n")
            dest.write(buf)
    check(
        sha.hexdigest() == expected["sha256"] and rows == expected["rows"],
        "恢复期间数据文件发生变化",
    )


def objects(c):
    with c.cursor(name=uid("objects")) as cur:
        cur.execute("""SELECT DISTINCT tenant,workspace,body->>'sha256' AS sha,
            (body->>'bytes')::int AS size FROM entity WHERE kind='media'
            ORDER BY tenant,workspace,sha,size""")
        for row in cur:
            yield [digest([row["tenant"], row["workspace"]]), row["sha"], row["size"]]


def check_object(root, row, destination=None):
    scope, sha, size = row
    check(HEX.fullmatch(scope) and HEX.fullmatch(sha) and 0 < size <= 32 * 1024**2, "对象索引越界")
    rel = Path("objects") / scope / sha[:2] / sha
    path = root / rel
    check(path.resolve() == path and regular(path).stat().st_size == size, "对象大小或路径错误")
    # A single bounded immutable read prevents a copy following a stale hash check.
    data = path.read_bytes()
    check(len(data) == size and digest(data) == sha, "对象校验失败")
    if destination:
        copy = destination / rel
        copy.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        write(copy, data)
        check(measure(copy) == sha, "落盘后对象摘要不一致")


def inventory(c, root, destination=None):
    h = hashlib.sha256()
    count = 0
    for row in objects(c):
        check_object(root, row, destination)
        line = canonical(row) + b"\n"
        h.update(line)
        if destination:
            destination_file = destination / "objects.ndjson"
            with destination_file.open("ab") as f:
                f.write(line)
        count += 1
    return {"count": count, "sha256": h.hexdigest()}


def public_keys(home):
    old = home / "public-keys.json"
    keys = json.loads(regular(old).read_bytes()) if old.exists() else {}
    key = bytes.fromhex(regular(home / "signing.key").read_text().strip())
    public = Ed25519PrivateKey.from_private_bytes(key).public_key().public_bytes_raw().hex()
    keys[digest(public)] = public
    return keys


def audit(c, keys):
    """Check signed package bytes, media indexes, per-step costs and every reservation."""
    for key, value in keys.items():
        check(HEX.fullmatch(value) and digest(value) == key, "签名公钥档案错误")
    with c.cursor(name=uid("manifests")) as cur:
        cur.execute("SELECT body FROM entity WHERE kind='package'")
        for row in cur:
            body = row["body"]
            data = canonical(body["manifest"])
            check(
                base64.b64decode(body["canonical"], validate=True) == data
                and digest(data) == body["manifestHash"]
                and body["keyId"] in keys,
                "签名清单内容或公钥不匹配",
            )
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[body["keyId"]])).verify(
                bytes.fromhex(body["signature"]), data
            )
    check(
        not c.execute("""SELECT 1 FROM entity m LEFT JOIN visual_state s USING(tenant,workspace)
        WHERE m.kind='media' AND m.body->>'mime' LIKE 'image/%' AND NOT EXISTS
        (SELECT 1 FROM visual_feature f WHERE (f.tenant,f.workspace,f.rendition,f.generation)
         =(m.tenant,m.workspace,m.id,s.active)) LIMIT 1""").fetchone(),
        "缺失已启用的图像索引",
    )
    # An empty or stale posting list silently degrades text search while vector queries still work.
    check(
        not c.execute("""SELECT 1 FROM visual_feature f, unnest(f.tags) tag
            WHERE NOT EXISTS (SELECT 1 FROM visual_term t WHERE
            (t.tenant,t.workspace,t.generation,t.term,t.rendition)=
            (f.tenant,f.workspace,f.generation,tag,f.rendition)) LIMIT 1""").fetchone()
        and not c.execute("""SELECT 1 FROM visual_term t JOIN visual_feature f
            USING (tenant,workspace,generation,rendition)
            WHERE NOT (t.term=ANY(f.tags)) LIMIT 1""").fetchone(),
        "图像关键词索引与特征不一致",
    )
    balances = {}
    for row in c.execute("SELECT tenant,workspace,id,body FROM entity WHERE kind='budget'"):
        body = row["body"]
        reserved, spent = body["reservedMinor"], body["spentMinor"]
        check(min(reserved, spent) >= 0 and reserved + spent <= body["capMinor"], "账本已超限")
        balances[row["tenant"], row["workspace"], row["id"]] = [body["currency"], reserved, spent]
    open_count = 0
    sums = {}
    with c.cursor(name=uid("jobs")) as cur:
        cur.execute("SELECT tenant,workspace,body FROM entity WHERE kind='job'")
        for row in cur:
            j = row["body"]
            reserved = spent = 0
            for step in j["steps"]:
                if step["status"] in ("queued", "running", "unknown"):
                    reserved += step["capMinor"]
                    open_count += 1
                elif step["status"] in ("completed", "accounted"):
                    check(0 <= step["actualMinor"] <= step["capMinor"], "单步核销超限")
                    spent += step["actualMinor"]
            check(
                reserved == j["reservedMinor"] and spent == j["actualMinor"], "作业分项与账本不符"
            )
            if j.get("budgetRef"):
                balance = balances.get((row["tenant"], row["workspace"], j["budgetRef"]))
                check(balance and balance[0] == j["currency"], "作业引用账本或币种错误")
                balance[1] -= reserved
                balance[2] -= spent
            else:
                check(not reserved and not spent, "存在无账本的开销")
            pair = sums.setdefault(j["currency"], {"reservedMinor": 0, "spentMinor": 0})
            pair["reservedMinor"] += reserved
            pair["spentMinor"] += spent
    check(all(b[1:] == [0, 0] for b in balances.values()), "账本总额与作业不符")
    return {"unsettledSteps": open_count, "ledger": sums}


def create(home, snapshot):
    source = private(home)
    with staging(snapshot, source) as target, reader(source) as c:
        schema = stamp(c)
        keys = public_keys(source)
        ledger = audit(c, keys)
        system = c.execute(
            "SELECT system_identifier::text AS id FROM pg_control_system()"
        ).fetchone()["id"]
        files = {}
        for name in TABLES:
            with (target / (name + ".copy")).open("xb") as f:
                os.fchmod(f.fileno(), 0o600)
                files[name] = export(c, name, f)
        write(target / "objects.ndjson", b"")
        index = inventory(c, source, target)
        record = {
            "schema": VERSION,
            "source": system,
            "createdAt": now(),
            "database": schema,
            "publicKeys": keys,
            "tables": files,
            "objects": index,
            "audit": ledger,
        }
        data = canonical(record)
        write(target / "manifest.json", data)
        verify(target, digest(data))
    return {
        "snapshotId": digest(data),
        "createdAt": record["createdAt"],
        "objects": index["count"],
        **ledger,
    }


def verify(snapshot, receipt):
    root = private(snapshot)
    data = regular(root / "manifest.json").read_bytes()
    check(digest(data) == receipt, "清单与独立回执不匹配")
    record = json.loads(data)
    check(
        record["schema"] == VERSION and record["tables"].keys() == TABLES.keys(), "备份格式不匹配"
    )
    for name, meta in record["tables"].items():
        check(measure(root / (name + ".copy")) == meta["sha256"], "数据表备份摘要错误")
    index = regular(root / "objects.ndjson")
    check(measure(index) == record["objects"]["sha256"], "对象目录摘要错误")
    count = 0
    with index.open("rb") as f:
        for line in f:
            check_object(root, json.loads(line))
            count += 1
    check(count == record["objects"]["count"], "对象数与清单不符")
    return record


def quarantine(c, root, receipt):
    """New identity namespace and signing key. Preserve unresolved costs without dispatch."""
    c.execute("UPDATE principal SET enabled=false")
    write(root / "signing.key", secrets.token_hex(32).encode())
    spaces = c.execute(
        "SELECT DISTINCT tenant,workspace FROM principal ORDER BY tenant,workspace"
    ).fetchall()
    check(
        any((r["tenant"], r["workspace"]) == ("local", "main") for r in spaces), "缺少本机主工作区"
    )
    reports = []
    for row in spaces:
        scope = (row["tenant"], row["workspace"])
        actor = uid("recovery")
        secret = secrets.token_hex(32)
        filename = "admin.key" if scope == ("local", "main") else actor + ".key"
        write(root / filename, secret.encode())
        c.execute(
            """INSERT INTO principal(digest,tenant,workspace,actor,consumer,role,purposes)
            VALUES (%s,%s,%s,%s,'studio','admin',ARRAY['*'])""",
            (digest(secret.encode()), *scope, actor),
        )
        counts = {"grant": 0, "request": 0, "job": 0}
        with c.cursor(name=uid("quarantine")) as cur:
            cur.execute(
                """SELECT kind,id,body FROM entity WHERE tenant=%s AND workspace=%s AND
              ((kind='grant' AND body->>'status'='active') OR
               (kind='request' AND body->>'status'='pending') OR
               (kind='job' AND body->>'status' IN ('queued','unknown','running','partial','failed')))""",
                scope,
            )
            for item in cur:
                kind, body = item["kind"], item["body"]
                if kind == "grant":
                    body.update(status="revoked", revokedAt=now(), reason="RESTORE_REVIEW")
                elif kind == "request":
                    body.update(status="deny", response="RESTORE_REVIEW", decidedBy=actor)
                else:
                    body.update(cancelReason="RESTORE_REVIEW", updatedAt=now())
                    if body["status"] in ("queued", "unknown", "running"):
                        body["status"] = "unknown"
                        for step in body["steps"]:
                            if step["status"] in ("queued", "running"):
                                step.update(status="unknown", error="RESTORE_RECONCILE")
                c.execute(
                    "UPDATE entity SET body=%s WHERE tenant=%s AND workspace=%s AND id=%s",
                    (Jsonb(body), *scope, item["id"]),
                )
                counts[kind] += 1
        c.execute(
            """INSERT INTO outbox(tenant,workspace,actor,action,target,detail)
            VALUES (%s,%s,%s,'recovery.quarantine',%s,%s)""",
            (*scope, actor, receipt, Jsonb(counts)),
        )
        reports.append({**row, "actor": actor, "credentialsFile": filename, "isolated": counts})
    return reports


def rewind(c, old, meta, receipt):
    # Only the draft fields are taken from history. All authorization and accounting are newer.
    c.execute("CREATE TEMP TABLE history (LIKE entity) ON COMMIT DROP")
    load(c, old / "entity.copy", "history", meta["tables"]["entity"])
    c.execute("CREATE UNIQUE INDEX ON history(tenant,workspace,id)")
    check(
        not c.execute("""SELECT 1 FROM history h LEFT JOIN entity e USING(tenant,workspace,id)
       WHERE e.id IS NULL OR e.kind<>h.kind OR (e.kind IN ('revision','media','receipt','package')
       AND e.body<>h.body) LIMIT 1""").fetchone(),
        "历史与最新快照不属于同一条记录链",
    )
    changed = 0
    with c.cursor(name=uid("drafts")) as cur:
        cur.execute("""SELECT h.tenant,h.workspace,h.body AS before,e.body AS current
            FROM history h JOIN entity e USING(tenant,workspace,id) WHERE h.kind='asset'
            AND e.body->>'status'<>'disabled' AND h.body->>'status'<>'disabled'
            AND h.body->>'hash'<>e.body->>'hash'""")
        for row in cur:
            tenant, workspace = row["tenant"], row["workspace"]
            current, prior = row["current"], row["before"]
            # Use the RLS runtime for catalog validation, including recursive membership checks.
            c.execute("SET LOCAL ROLE assets_app")
            s = Store(
                c,
                {
                    "tenant": tenant,
                    "workspace": workspace,
                    "actor": "system.restore",
                    "role": "admin",
                },
            )
            current["draftId"] = uid("draft")
            updated = catalog.update(
                s, current, {"name": prior["name"], "content": prior["content"]}
            )
            s.save("asset", updated["assetId"], updated)
            s.event("recovery.draft", updated["assetId"], snapshot=receipt)
            c.execute("RESET ROLE")
            changed += 1
    return changed


@contextmanager
def vector_mode(mode):
    old = os.environ.get("ASSETS_PGVECTOR")
    os.environ["ASSETS_PGVECTOR"] = mode
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("ASSETS_PGVECTOR", None)
        else:
            os.environ["ASSETS_PGVECTOR"] = old


def restore(snapshot, receipt, destination, drafts=None):
    latest = private(snapshot)
    record = verify(latest, receipt)
    sources = [latest]
    if drafts:
        old, previous_id = private(drafts[0]), drafts[1]
        past = verify(old, previous_id)
        check(
            record["source"] == past["source"]
            and record["database"] == past["database"]
            and past["createdAt"] < record["createdAt"],
            "历史快照与当前来源或顺序不符",
        )
        sources.append(old)
    with staging(destination, *sources) as root:
        with vector_mode(record["database"]["vector"]), cluster(root) as (owner, _):
            with psycopg.connect(owner, row_factory=dict_row) as c:
                check(stamp(c) == record["database"], "数据库列或向量类型不一致")
                for table in TABLES:
                    load(c, latest / (table + ".copy"), table, record["tables"][table])
                    check(export(c, table) == record["tables"][table], "恢复后表摘要不匹配")
                for table, column in (("entity", "serial"), ("outbox", "seq")):
                    c.execute(
                        sql.SQL(
                            "SELECT setval(pg_get_serial_sequence(%s,%s),coalesce(max({}),0)+1,false) FROM {}"
                        ).format(sql.Identifier(column), sql.Identifier(table)),
                        (table, column),
                    )
                check(audit(c, record["publicKeys"]) == record["audit"], "恢复后账本不符")
                write(root / "objects.ndjson", b"")
                check(inventory(c, latest, root) == record["objects"], "对象和媒体记录不一致")
                write(root / "public-keys.json", canonical(record["publicKeys"]))
                isolated = quarantine(c, root, receipt)
                changed = 0
                if drafts:
                    changed = rewind(c, old, past, previous_id)
            with psycopg.connect(owner, row_factory=dict_row) as c:
                check(
                    not c.execute("""SELECT 1 FROM entity WHERE
                  (kind='job' AND body->>'status' IN ('queued','running')) OR
                  (kind='grant' AND body->>'status'='active') LIMIT 1""").fetchone(),
                    "隔离未完成",
                )
                check(audit(c, record["publicKeys"]) == record["audit"], "隔离后账本不符")
                check(inventory(c, root) == record["objects"], "恢复后对象不一致")
                check(
                    c.execute("SELECT count(*) AS n FROM principal WHERE enabled").fetchone()["n"]
                    == len(isolated),
                    "旧身份仍可能有效",
                )
        summary = {
            "snapshotId": receipt,
            "recoveredAt": now(),
            "drafts": changed,
            **record["audit"],
        }
        write(root / "recovery.json", canonical({**summary, "spaces": isolated}))
    return summary


def main():
    parser = argparse.ArgumentParser(description="本机离线备份和隔离恢复")
    sub = parser.add_subparsers(dest="command", required=True)
    create_cmd = sub.add_parser("create")
    create_cmd.add_argument("--home", required=True)
    restore_cmd = sub.add_parser("restore")
    restore_cmd.add_argument("--destination", required=True)
    restore_cmd.add_argument("--drafts-from")
    restore_cmd.add_argument("--drafts-id")
    verify_cmd = sub.add_parser("verify")
    for cmd in (create_cmd, restore_cmd, verify_cmd):
        cmd.add_argument("--snapshot", required=True)
    for cmd in (restore_cmd, verify_cmd):
        cmd.add_argument("--snapshot-id", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == "create":
            result = create(args.home, args.snapshot)
        elif args.command == "verify":
            meta = verify(args.snapshot, args.snapshot_id)
            result = {"verified": True, "objects": meta["objects"]["count"], **meta["audit"]}
        else:
            check(bool(args.drafts_from) == bool(args.drafts_id), "历史目录和摘要需要成对提供")
            drafts = (args.drafts_from, args.drafts_id) if args.drafts_from else None
            result = restore(args.snapshot, args.snapshot_id, args.destination, drafts)
    except Invalid as exc:
        parser.error(str(exc))
    except Exception as exc:
        # PostgreSQL errors and device paths can contain sensitive data. Do not echo them.
        parser.error("备份或恢复失败，未发布目标目录，错误类型 " + type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
