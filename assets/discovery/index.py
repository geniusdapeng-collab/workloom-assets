"""Versioned visual and OCR recall. All data access uses the caller's existing transaction."""

import heapq
import json
import os
from itertools import zip_longest

import numpy as np
import psycopg
from psycopg import sql

from ..core import integer, require, uid
from .language import appearance, terms
from .media import VERSION, visual
from .retrieval import _configured_model, _reference

BALANCED = "balanced-v1"
DETAIL = "detail-v1"
DIMENSION = 284


def _native(c):
    row = c.execute("""SELECT atttypid='bytea'::regtype AS portable
        FROM pg_attribute WHERE attrelid='visual_feature'::regclass AND attname='embedding'""").fetchone()
    return not (row["portable"] if isinstance(row, dict) else row[0])


def migrate(conn, runtime_role: str):
    """Install per-database storage. Keep the original storage type across migrations."""
    choice = os.getenv("ASSETS_PGVECTOR", "auto")
    require(choice in ("required", "off", "auto"), "BAD_VECTOR_MODE")
    native = False
    if choice != "off":
        try:
            with conn.transaction():
                conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                native = True
        except (
            psycopg.errors.InsufficientPrivilege,
            psycopg.errors.FeatureNotSupported,
            psycopg.errors.UndefinedFile,
        ):
            if choice == "required":
                raise
            native = False
    conn.execute("""CREATE TABLE IF NOT EXISTS visual_state (
        tenant text NOT NULL DEFAULT current_setting('app.tenant'),
        workspace text NOT NULL DEFAULT current_setting('app.workspace'),
        active text NOT NULL DEFAULT 'balanced-v1',
        staging text, previous text, epoch integer NOT NULL DEFAULT 1,
        PRIMARY KEY (tenant,workspace)
    )""")
    kind = (
        sql.SQL("vector(284)") if native else sql.SQL("bytea CHECK(octet_length(embedding)=1136)")
    )
    conn.execute(
        sql.SQL("""CREATE TABLE IF NOT EXISTS visual_feature (
        tenant text NOT NULL DEFAULT current_setting('app.tenant'),
        workspace text NOT NULL DEFAULT current_setting('app.workspace'),
        rendition text NOT NULL, generation text NOT NULL, tags text[] NOT NULL,
        embedding {} NOT NULL,
        PRIMARY KEY (tenant,workspace,generation,rendition),
        FOREIGN KEY (tenant,workspace,rendition) REFERENCES entity
    )""").format(kind)
    )
    native = _native(conn)
    require(
        choice != "required" or native,
        "VECTOR_MIGRATION_REQUIRED",
        "已有二进制索引，请先在独立数据库完成向量迁移",
        409,
    )
    # Array overlap cannot use its GIN operator under a row security barrier.
    # Keep one posting per token with ordinary, scope-prefixed equality keys.
    conn.execute("""CREATE TABLE IF NOT EXISTS visual_term (
        tenant text NOT NULL DEFAULT current_setting('app.tenant'),
        workspace text NOT NULL DEFAULT current_setting('app.workspace'),
        generation text NOT NULL, term text NOT NULL, rendition text NOT NULL,
        PRIMARY KEY (tenant,workspace,generation,term,rendition),
        FOREIGN KEY (tenant,workspace,generation,rendition) REFERENCES visual_feature
    )""")
    if native and os.getenv("ASSETS_SEARCH_ANN") == "on":
        conn.execute(
            "CREATE INDEX IF NOT EXISTS visual_hnsw ON visual_feature USING hnsw (embedding vector_ip_ops)"
        )
    for name in ("visual_state", "visual_feature", "visual_term"):
        table = sql.Identifier(name)
        conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table))
        conn.execute(sql.SQL("DROP POLICY IF EXISTS by_space ON {}").format(table))
        conn.execute(
            sql.SQL("""CREATE POLICY by_space ON {} USING
            (tenant=current_setting('app.tenant',true) AND workspace=current_setting('app.workspace',true))""").format(
                table
            )
        )
        grant = (
            sql.SQL("SELECT,INSERT,UPDATE") if name == "visual_state" else sql.SQL("SELECT,INSERT")
        )
        conn.execute(
            sql.SQL("GRANT {} ON {} TO {}").format(grant, table, sql.Identifier(runtime_role))
        )


def _state(s, lock=""):
    if lock:
        s.c.execute("INSERT INTO visual_state DEFAULT VALUES ON CONFLICT DO NOTHING")
    row = s.c.execute(
        "SELECT active, staging, previous, epoch FROM visual_state " + lock
    ).fetchone()
    return row or dict(active=BALANCED, staging=None, previous=None, epoch=1)


def _projection(v, generation):
    vector = np.array(v, dtype="<f4")
    require(vector.shape == (DIMENSION,) and np.isfinite(vector).all(), "BAD_VECTOR")
    if generation == DETAIL:
        # Increase the impact of oriented edge histograms, preserving the color grid.
        vector[156:] *= 1.8
    norm = float(np.linalg.norm(vector))
    require(norm > 0, "EMPTY_VECTOR")
    return vector / norm


def _tags(text, appearance_tags=()):
    tokens, concepts = terms(text)
    return sorted({t for t in tokens if len(t) <= 128})[:512] + sorted(
        ":" + k for k in concepts | set(appearance_tags)
    )


def _insert(s, record, generation, native):
    data = record["analysis"]
    features = data["features"]
    require(features.get("version") == VERSION, "STALE_ENCODER", "请先重新提取原件特征", 409)
    vector = _projection(features["vector"], generation)
    tags = _tags(
        " ".join(
            [
                str(record.get("role", "")),
                str(record.get("source", "")),
                json.dumps(record.get("metadata", {}), ensure_ascii=False)[:6000],
                data.get("text", "")[:20000],
            ]
        ),
        appearance(features, data["width"], data["height"]),
    )
    payload = json.dumps(vector.tolist()) if native else vector.tobytes()
    cur = s.c.execute(
        """INSERT INTO visual_feature(rendition,generation,tags,embedding)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (record["renditionId"], generation, tags, payload),
    )
    if cur.rowcount:
        s.c.execute(
            """INSERT INTO visual_term(generation,term,rendition)
            SELECT %s,t,%s FROM unnest(%s::text[]) t ON CONFLICT DO NOTHING""",
            (generation, record["renditionId"], tags),
        )
    return cur.rowcount


def add(s, record):
    """Write active, shadow and rollback generations with the immutable media record."""
    if not record["mime"].startswith("image/"):
        return
    state = _state(s, "FOR SHARE")
    native = _native(s.c)
    for generation in {state["active"], state["staging"], state["previous"]} - {None}:
        _insert(s, record, generation, native)


def _missing(s, generation, limit):
    return s.c.execute(
        """SELECT body FROM entity m WHERE m.kind='media'
      AND m.body->>'mime' LIKE 'image/%%' AND NOT EXISTS (
        SELECT 1 FROM visual_feature f WHERE f.generation=%s AND f.rendition=m.id
      ) ORDER BY m.serial LIMIT %s""",
        (generation, limit),
    ).fetchall()


def status(s, **_):
    s.allow()
    state = _state(s)
    counts = s.c.execute(
        """SELECT generation, count(*) AS n FROM visual_feature GROUP BY generation"""
    )
    return {
        **state,
        "storage": "pgvector" if _native(s.c) else "bytea",
        "counts": {r["generation"]: r["n"] for r in counts},
        "encoder": VERSION,
        "dimensions": DIMENSION,
    }


def manage(s, b, **_):
    """Build one bounded batch, atomically switch, or swap back. Replays use the API's key."""
    s.allow()
    state = _state(s, "FOR UPDATE")
    action = b["action"]
    target = state["previous"] if action == "rollback" else b.get("target")
    require(target in (BALANCED, DETAIL), "UNKNOWN_INDEX", "索引不存在", 409)
    n = 0
    if action == "build":
        if target != state["active"]:
            require(not state["staging"] or state["staging"] == target, "INDEX_BUSY", status=409)
            s.c.execute("UPDATE visual_state SET staging=%s", (target,))
        native = _native(s.c)
        for row in _missing(s, target, integer(b.get("limit", 250), 1, 1000)):
            n += _insert(s, row["body"], target, native)
    else:
        require(action in ("activate", "rollback"))
        require(integer(b["epoch"]) == state["epoch"], "STALE_INDEX", "索引版本已变化", 409)
        require(
            target != state["active"] and (action == "rollback" or target == state["staging"]),
            "INDEX_NOT_STAGED",
            "请先构建候选索引",
            409,
        )
        require(not _missing(s, target, 1), "INCOMPLETE_INDEX", "尚有素材未索引", 409)
        s.c.execute(
            """UPDATE visual_state SET active=%s,previous=active,
                            staging=NULL,epoch=epoch+1""",
            (target,),
        )
    result = status(s)
    result.update(inserted=n, complete=not bool(_missing(s, target, 1)))
    s.event("index." + action, target, epoch=result["epoch"], inserted=n)
    return result


def _portable(s, generation, q, limit):
    """Bound client memory when the extension isn't installed."""
    best = []
    with s.c.cursor(name=uid("recall")) as cur:
        cur.execute(
            "SELECT rendition, embedding FROM visual_feature WHERE generation=%s", (generation,)
        )
        while rows := cur.fetchmany(2048):
            matrix = np.frombuffer(b"".join(r["embedding"] for r in rows), "<f4").reshape(
                len(rows), -1
            )
            batch = [
                (float(score), r["rendition"]) for score, r in zip(matrix @ q, rows, strict=True)
            ]
            best = heapq.nlargest(limit, best + batch)
    return [rid for _, rid in best]


def _visual(s, generation, q, limit):
    v = _projection(q, generation)
    if not _native(s.c):
        return _portable(s, generation, v, limit)
    params = (generation, json.dumps(v.tolist()), limit)
    if os.getenv("ASSETS_SEARCH_ANN") == "on":
        s.c.execute("SET LOCAL hnsw.ef_search = 600")
        rows = s.c.execute(
            """SELECT rendition FROM visual_feature WHERE generation=%s
            ORDER BY embedding <#> %s::vector LIMIT %s""",
            params,
        ).fetchall()
        if len(rows) == limit:
            return [row["rendition"] for row in rows]
    # Force exact ranking when ANN is off or filtering excluded ANN neighbors.
    rows = s.c.execute(
        """SELECT rendition FROM visual_feature WHERE generation=%s
        ORDER BY (embedding <#> %s::vector)+0, rendition DESC LIMIT %s""",
        params,
    )
    return [row["rendition"] for row in rows]


def nearest(
    s, reference: bytes | None, text: str, region: list | None, limit: int = 500, *, generation=None
) -> list[str]:
    """Staff recall only. The caller must re-read candidate media and apply all hard filters."""
    require(s.staff, "FORBIDDEN", "仅制作成员可查询原件", 403)
    integer(limit, 1, 1000)
    require(isinstance(text, str) and len(text) <= 2048)
    state = _state(s)
    if generation is None:
        generation = state["active"]
    else:
        s.allow()
        require(
            generation in (state["active"], state["staging"], state["previous"]), "UNKNOWN_INDEX"
        )
    lanes = []
    if reference is not None:
        features = visual(_reference(reference, region))
        lanes.append(_visual(s, generation, features["vector"], limit))
    else:
        require(region is None)
    if text.strip():
        tags = _tags(text)
        rows = s.c.execute(
            """SELECT hits.rendition FROM unnest(%s::text[]) q(tag)
            CROSS JOIN LATERAL (
                SELECT rendition FROM visual_term WHERE generation=%s AND term=q.tag
                ORDER BY rendition DESC LIMIT %s
            ) hits GROUP BY hits.rendition ORDER BY count(*) DESC, hits.rendition DESC LIMIT %s""",
            (tags, generation, limit, limit),
        )
        lanes.append([row["rendition"] for row in rows])
        model = _configured_model()
        v = model.encode(text) if model else None
        if v is not None:
            lanes.append(_visual(s, generation, v, limit))
    ids = {}
    for batch in zip_longest(*lanes):
        for item in batch:
            if item is not None:
                ids[item] = True
            if len(ids) == limit:
                return list(ids)
    return list(ids)
