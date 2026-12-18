"""Single business API used by the browser, CLI and MCP process."""

import logging
import re
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import Body, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout

from . import access, agents, catalog, evaluation, integration, jobs, media, search, supply
from .core import Problem, Store, connect, digest, future, identify, require, uid
from .discovery import index as visual_index

log = logging.getLogger("assets")
STATIC = Path(__file__).parent / "static"
bearer = HTTPBearer(auto_error=False)
rates = defaultdict(deque)
rate_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app):
    supply.public_key()
    app.state.pool = connect()
    try:
        yield
    finally:
        app.state.pool.close()


app = FastAPI(
    title="WorkLoom Assets", version="1.0", lifespan=lifespan, docs_url=None, redoc_url=None
)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


def error(req, code, message, status, issues=()):
    return JSONResponse(
        dict(
            code=code,
            message=message,
            requestId=req.state.request_id,
            issues=issues,
            retryable=status in (429, 503),
        ),
        status_code=status,
        headers={"Retry-After": "60"} if status == 429 else None,
    )


@app.middleware("http")
async def protect(req, call_next):
    req.state.request_id = uid("req")
    try:
        if req.method in ("POST", "PATCH"):
            length = int(req.headers.get("Content-Length", "-1"))
            require(
                0 <= length <= (45 * 1024**2 if req.url.path.endswith("/complete") else 1024**2),
                "BODY_LIMIT",
                "请求长度不合规",
                413,
            )
        result = await call_next(req)
    except Problem as exc:
        result = error(req, exc.code, exc.message, exc.status, exc.issues)
    except (
        psycopg.errors.UniqueViolation,
        psycopg.errors.DeadlockDetected,
        psycopg.errors.SerializationFailure,
    ):
        result = error(req, "CONFLICT", "已存在或并发冲突，请重新查询", 409)
    except (psycopg.Error, OSError, PoolTimeout) as exc:
        log.warning("storage unavailable %s %s", req.state.request_id, type(exc).__name__)
        result = error(req, "UNAVAILABLE", "服务暂不可用，请用原请求号查询", 503)
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        OverflowError,
        RecursionError,
    ):
        result = error(req, "INVALID_INPUT", "请检查字段、文件格式或参数范围", 422)
    except Exception as exc:
        log.error("internal failure %s %s", req.state.request_id, type(exc).__name__)
        result = error(req, "INTERNAL", "处理失败，请凭请求编号排查", 500)
    result.headers.update(
        {
            "X-Request-ID": req.state.request_id,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        }
    )
    return result


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return error(req, "INVALID_BODY", "需要 JSON 对象", 422)


def throttle(actor):
    t = time.monotonic()
    with rate_lock:
        window = rates[actor]
        while window and window[0] <= t - 60:
            window.popleft()
        require(len(window) < 2400, "LIMIT", "请求过于频繁", 429)
        window.append(t)


def register(method, path, fn, roles="", status=200, cache=True):
    writes = method != "GET"

    def transact(req, auth, body):
        require(auth and auth.scheme.lower() == "bearer", "UNAUTHENTICATED", "请登录", 401)
        with req.app.state.pool.connection() as c:
            user = identify(c, auth.credentials)
            throttle((user["tenant"], user["workspace"], user["actor"]))
            s = Store(c, user)
            if roles:
                s.allow(*roles.split())
            match = req.headers.get("If-Match", "")
            params = dict(req.path_params)
            key = req.headers.get("Idempotency-Key", "")
            if writes:
                fingerprint = digest([method, req.url.path, body, match])
                replay = s.replay(key, fingerprint)
                if replay is not None:
                    if fn == supply.package:
                        supply.verify(s, replay["manifest"])
                    elif fn == supply.authorize:
                        supply.verify(s, supply.owned(s, "package", params["id"])["manifest"])
                        require(
                            future(replay["expiresAt"]),
                            "EXPIRED",
                            "原决定已过期，请重新申请取件",
                            403,
                        )
                    elif fn == supply.resolve:
                        supply.verify(
                            s,
                            {**replay, "items": [i for i in replay["items"] if "revisionId" in i]},
                        )
                    return replay
            result = fn(s=s, b=body, q=dict(req.query_params), match=match, **params)
            if writes and cache:
                s.remember(key, fingerprint, result)
                target = next(
                    (
                        result.get(k)
                        for k in (
                            "usageId",
                            "decisionId",
                            "packageId",
                            "resolveId",
                            "jobId",
                            "planId",
                            "grantId",
                            "reviewId",
                            "revisionId",
                            "assetId",
                            "renditionId",
                            "requestId",
                            "uploadId",
                            "evaluationId",
                            "id",
                        )
                        if result.get(k)
                    ),
                    params.get("id", "batch"),
                )
                if fn in (catalog.disable, catalog.restore):
                    target = params["id"]
                s.event(
                    method + " " + path,
                    target,
                    requestId=req.state.request_id,
                    requestHash=fingerprint,
                )
            return result

    def get(req: Request, auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        return transact(req, auth, {})

    def change(
        req: Request,
        body: dict = Body(...),
        auth: HTTPAuthorizationCredentials | None = Depends(bearer),
    ):
        # Write responses already contain JSON-compatible values, also stored in replay.
        return JSONResponse(transact(req, auth, body), status_code=status)

    parameters = [
        {"name": x, "in": "path", "required": True, "schema": {"type": "string"}}
        for x in re.findall(r"{(\w+)}", path)
    ]
    if writes:
        parameters.append(
            {
                "name": "Idempotency-Key",
                "in": "header",
                "required": True,
                "schema": {"type": "string"},
            }
        )
    if method == "PATCH":
        parameters.append(
            {"name": "If-Match", "in": "header", "required": True, "schema": {"type": "string"}}
        )
    app.add_api_route(
        "/v1/" + path,
        change if writes else get,
        methods=[method],
        status_code=status,
        name=method + " " + path,
        openapi_extra={"parameters": parameters},
        tags=[path.split("/")[0]],
    )


STAFF = "editor reviewer rights"


def entity(kind):
    def get(s, id, **_):
        return s.find(kind, id)

    return get


def listing(kind, field=None):
    def page(s, q, **_):
        if field and q.get(field):
            return s.page(kind, q, "body->>%s=%s", [field, q[field]])
        return s.page(kind, q)

    return page


def get(path, fn, roles=STAFF):
    register("GET", path, fn, roles)


def post(path, fn, roles="editor", status=201, cache=True):
    register("POST", path, fn, roles, status, cache)


get("me", lambda s, **kw: {**s.user, "publicKey": supply.public_key()}, "")
get("identities", access.identities, "admin")
post("identities", access.provision, "admin")
post("identities/{id}/disable", access.disable, "admin", 200)
get("assets", catalog.listing)
get("assets/{id}", entity("asset"))
get("assets/{id}/revisions", access.history)
post("revisions/{id}/withdraw", access.withdraw, "rights", 200)
get("assets/{id}/revisions/{rev}", catalog.revision)
post("assets", catalog.create)
register("PATCH", "drafts/{id}", catalog.patch, "editor")
post("batch", catalog.batch, status=200)
post("assets/{id}/restore", catalog.restore)
post("assets/{id}/disable", catalog.disable, "rights", 200)
get("reviews", listing("review", "draftId"))
post("reviews", catalog.review, "reviewer")
post("releases", catalog.release, "reviewer")
post("uploads", media.upload)
post("uploads/{id}/complete", media.complete)
get("media", listing("media", "origin"))
get("media/{id}", entity("media"))
get("media/{id}/file", lambda s, id, **kw: media.binary(s, id))
post("imports", media.import_result)
get("grants", listing("grant", "targetId"))
post("grants", access.grant, "rights")
post("grants/{id}/revoke", access.revoke, "rights", 200)
get("requests", access.requests, "")
post("requests", access.request, "")
post("requests/{id}/decide", access.decide, "rights", 200)
get("events", access.events)
get("alerts", access.alerts)
get("impacts", access.impacts)
post("resolve", supply.resolve, "", 200)
post("packages", supply.package, "")
post("packages/{id}/authorize", supply.authorize, "", 200)
get("decisions/{id}/files/{mid}", supply.download, "")
post("usages", supply.usage, "")

get("capabilities", agents.abilities)
post("search", search.search, "", 200, False)
get("plans", listing("plan"))
get("plans/{id}", entity("plan"))
post("plans", agents.plan)
post("jobs", jobs.submit, status=202)
get("jobs", listing("job", "status"))
get("jobs/{id}", entity("job"))
get("receipts/{id}", entity("receipt"))
post("jobs/{id}/cancel", jobs.cancel, status=200)
post("jobs/{id}/retry", jobs.retry, status=202)
post("jobs/{id}/reconcile", jobs.reconcile, "admin", 200)
post("budgets", jobs.budget, "admin")
get("budgets", listing("budget"))
get("index", visual_index.status, "admin")
post("index", visual_index.manage, "admin", 200)
get("cases", evaluation.cases, "editor reviewer")
get("evaluations", evaluation.listing, "editor reviewer")
get("evaluations/{id}", evaluation.detail, "editor reviewer")
post("evaluations", evaluation.start, "editor reviewer")
post("evaluations/{id}/vote", evaluation.vote, "editor reviewer", 200)
post("legacy", integration.migrate_record)
post("supplements", integration.supplement, "")
get("supplements", integration.list_needs, "")
post("supplements/{id}/reply", integration.respond)
