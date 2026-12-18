"""All integration tests use a disposable real PostgreSQL cluster and live socket."""

import secrets
import socket
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
import uvicorn

from assets.core import bootstrap, uid
from assets.local import cluster
from assets.server import app


class Api:
    def __init__(self, http, token):
        self.http = http
        self.token = token
        self.headers = {"Authorization": "Bearer " + token}

    def request(self, method, path, body=None, key=None, etag=None):
        headers = {**self.headers, "Idempotency-Key": key or uid("test")}
        if etag:
            headers["If-Match"] = etag
        return self.http.request(
            method, path if path.startswith("/") else "/v1/" + path, headers=headers, json=body
        )

    def call(self, path, body=None, code=None, key=None, etag=None):
        res = self.request(
            "PATCH" if etag else "POST" if body is not None else "GET", path, body, key, etag
        )
        assert res.status_code == (code or res.status_code) and (code or res.is_success), (
            res.status_code,
            path,
            res.text[:300],
        )
        return res.json()

    def user(self, role="editor", purposes=None, consumer="studio"):
        token = secrets.token_hex(32)
        self.call(
            "identities",
            dict(
                actor=uid(role),
                consumer=consumer,
                role=role,
                purposes=purposes or ["preview"],
                token=token,
            ),
        )
        return Api(self.http, token)


@contextmanager
def live():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        try:
            with httpx.Client(base_url=url, timeout=30, trust_env=False) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(15)
            assert not thread.is_alive()


@pytest.fixture(scope="session")
def platform(tmp_path_factory):
    root = tmp_path_factory.mktemp("platform")
    with cluster(root) as (owner, runtime), pytest.MonkeyPatch.context() as mp:
        mp.setenv("ASSETS_DATABASE_URL", runtime)
        mp.setenv("ASSETS_SIGNING_KEY", secrets.token_hex(32))
        mp.setenv("ASSETS_HOME", str(root))
        mp.setenv("ASSETS_OCR", "off")
        mp.delenv("ASSETS_COSTS", raising=False)
        with live() as http:
            yield owner, http


@pytest.fixture
def api(platform):
    owner, http = platform
    token = secrets.token_hex(32)
    space = uid("workspace")
    bootstrap(owner, "tenant", space, "admin", token)
    return Api(http, token)
