"""Run with python -m tools.load. Builds a disposable private database, never accepts a DSN."""

import argparse
import json
import math
import multiprocessing
import os
import secrets
import shutil
import socket
import statistics
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import uvicorn

from assets import worker
from assets.core import bootstrap, connect, uid
from assets.discovery import index
from assets.local import cluster, pg
from assets.server import app


def reserve(root, n):
    if shutil.disk_usage(root).free < n:
        raise RuntimeError("not enough free space for the isolated benchmark")


def fixtures(owner, root, subjects, tokens):
    for i, token in enumerate(tokens):
        bootstrap(owner, "bench", "shared", f"operator{i}", token)
    with psycopg.connect(owner, autocommit=True) as c:
        native = index._native(c)
        c.execute("SET app.tenant='bench'")
        c.execute("SET app.workspace='shared'")
        c.execute(
            """INSERT INTO entity(kind,id,body)
          SELECT 'asset','a'||n,jsonb_build_object(
            'assetId','a'||n,'revisionId','r'||n,'kind','scene','status','published','name','景点'||n,
            'content',jsonb_build_object('truth','verified','media',
                jsonb_build_array(jsonb_build_object('role','front','renditionId','m'||n))))
            FROM generate_series(1,%s) n""",
            (subjects,),
        )
        c.execute("""INSERT INTO entity(kind,id,body)
            SELECT 'revision',body->>'revisionId',body||'{"purposes":["preview"]}'::jsonb
            FROM entity WHERE kind='asset'""")
        c.execute("INSERT INTO visual_state DEFAULT VALUES")
        vector = (
            "array_fill(0.059339::real,ARRAY[284])::vector"
            if native
            else "decode(repeat('0000803d',284),'hex')"
        )
        for start in range(1, subjects * 10 + 1, 20000):
            reserve(root, 900_000_000)
            bounds = (start, min(start + 19999, subjects * 10))
            with c.transaction():
                c.execute(
                    """INSERT INTO entity(kind,id,body)
                    SELECT 'media','m'||n,jsonb_build_object(
                      'renditionId','m'||n,'role','front','origin','photo','mime','image/png',
                      'bytes',4096,'sha256',md5(n::text)||md5((-n)::text),'source','bench',
                      'parents','[]'::jsonb,'metadata',jsonb_build_object('name',
                         CASE WHEN n%%1000=0 THEN '稻田收割' ELSE '景点'||n END),
                      'analysis',jsonb_build_object('width',800,'height',600))
                    FROM generate_series(%s::integer,%s::integer) n""",
                    bounds,
                )
                c.execute(
                    """INSERT INTO visual_feature(rendition,generation,tags,embedding)
                    SELECT 'm'||n,'balanced-v1',CASE WHEN n%%1000=0
                    THEN ARRAY['稻田','田收','收割',':harvest'] ELSE ARRAY['景点',':peakview'] END,
                    """
                    + vector
                    + " FROM generate_series(%s::integer,%s::integer) n",
                    bounds,
                )
                c.execute(
                    """INSERT INTO visual_term(generation,term,rendition)
                    SELECT 'balanced-v1',unnest(CASE WHEN n%%1000=0
                        THEN ARRAY['稻田','田收','收割',':harvest'] ELSE ARRAY['景点',':peakview'] END),'m'||n
                    FROM generate_series(%s::integer,%s::integer) n""",
                    bounds,
                )
            if bounds[1] % 100000 == 0:
                print(
                    json.dumps(
                        {"loaded": bounds[1], "freeMB": shutil.disk_usage(root).free // 10**6}
                    ),
                    flush=True,
                )
        c.execute("VACUUM ANALYZE")
        counts = dict(c.execute("SELECT kind,count(*) FROM entity GROUP BY kind"))
        counts["indexed"] = c.execute("SELECT count(*) FROM visual_feature").fetchone()[0]
        counts["postings"] = c.execute("SELECT count(*) FROM visual_term").fetchone()[0]
        counts["storage"] = "pgvector" if native else "bytea"
        counts["databaseBytes"] = c.execute(
            "SELECT pg_database_size(current_database())"
        ).fetchone()[0]
        return counts


@contextmanager
def serve():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.025)
            if not server.started:
                raise RuntimeError("server did not start")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/v1/", trust_env=False, timeout=45
            ) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(20)


def send(client, token, path, body=None):
    res = client.request(
        "POST" if body else "GET",
        path,
        json=body,
        headers={"Idempotency-Key": uid("load"), "Authorization": "Bearer " + token},
    )
    if not res.is_success:
        raise RuntimeError(f"{path}: HTTP {res.status_code}")
    return res.json()


def launch(client, tokens):
    ids = []
    for i in range(10):
        p = send(
            client,
            tokens[i],
            "plans",
            dict(
                brief="三维空间生产",
                purpose="preview",
                outputs=[
                    dict(
                        key="space",
                        operation="scene",
                        params={"seed": i, "views": ["front"], "width": 256, "height": 256},
                    )
                ],
            ),
        )
        j = send(client, tokens[i], "jobs", dict(planId=p["planId"], planHash=p["planHash"]))
        ids.append(j["jobId"])
    return ids


def describe(samples):
    ok = sorted(value for _, value, err in samples if err is None)
    failures = [err for _, _, err in samples if err is not None]
    return dict(
        total=len(samples),
        success=len(ok),
        failures=failures,
        p50ms=round(statistics.median(ok), 2) if ok else None,
        p95ms=round(ok[math.ceil(0.95 * len(ok)) - 1], 2) if ok else None,
        maxMs=round(max(ok), 2) if ok else None,
    )


def produce(gate, pool):
    gate.wait()
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if worker.tick(pool, "bench", "shared"):
            return True
        time.sleep(0.05)
    return False


def start_process(gate):
    global process_gate
    process_gate = gate


def produce_process():
    pool = connect()
    try:
        return produce(process_gate, pool)
    finally:
        pool.close()


def measure(client, tokens, subjects, rounds, mode):
    jobs = launch(client, tokens)
    visitors = len(tokens)
    context = multiprocessing.get_context("spawn")
    gate = context.Barrier(visitors + 10, timeout=120)

    def browse(i):
        samples = []
        gate.wait()
        for j in range(rounds * 3):
            start = (i * 7919 + j * 971) % (subjects - 20) + 1
            case = ["exact", "resolve20", "semantic"][(i + j) % 3]
            t = time.perf_counter()
            try:
                if case == "exact":
                    asset = send(client, tokens[i], f"assets/a{start}")
                    if asset.get("assetId") != f"a{start}":
                        raise RuntimeError("wrong subject")
                elif case == "resolve20":
                    items = [
                        dict(
                            key=f"item{x}",
                            assetId=f"a{x}",
                            revisionId=f"r{x}",
                            media={"role": "front", "origin": "photo"},
                        )
                        for x in range(start, start + 20)
                    ]
                    result = send(
                        client,
                        tokens[i],
                        "resolve",
                        dict(purpose="preview", contextRef="bench", items=items),
                    )
                    if result["status"] != "ready" or len(result["items"]) != 20:
                        raise RuntimeError("incomplete resolution")
                else:
                    result = send(
                        client,
                        tokens[i],
                        "search",
                        dict(text="丰收", limit=20, scope="workspace", purpose="preview"),
                    )
                    if len(result["eligible"]) != 20 or not all(
                        "semantic" in x["ranks"] for x in result["eligible"]
                    ):
                        raise RuntimeError("missing semantic hits")
                err = None
            except (httpx.HTTPError, RuntimeError, KeyError) as exc:
                err = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            samples.append((case, (time.perf_counter() - t) * 1000, err))
        return samples

    if mode == "processes":
        render = ProcessPoolExecutor(
            max_workers=10, mp_context=context, initializer=start_process, initargs=(gate,)
        )
    else:
        render = ThreadPoolExecutor(max_workers=10)
    with render, ThreadPoolExecutor(max_workers=visitors) as pool:
        if mode == "processes":
            producers = [render.submit(produce_process) for _ in jobs]
        else:
            producers = [render.submit(produce, gate, app.state.pool) for _ in jobs]
        readers = [pool.submit(browse, i) for i in range(visitors)]
        samples = [item for task in readers for item in task.result()]
        workers = sum(task.result() for task in producers)
    completed = 0
    intervals = []
    for i, jid in enumerate(jobs):
        job = send(client, tokens[i], "jobs/" + jid)
        if job["status"] == "completed":
            completed += 1
            step = job["steps"][0]
            send(client, tokens[i], "receipts/" + step["receiptId"])
            intervals.extend([(step["startedAt"], 1), (step["endedAt"], -1)])
    peak = active = 0
    for _, delta in sorted(intervals):
        active += delta
        peak = max(peak, active)
    return {
        "users": visitors,
        "rounds": rounds,
        "workerMode": mode,
        "workerCompletions": workers,
        "completedJobs": completed,
        "peakInFlightJobs": peak,
        "http": {
            case: describe([r for r in samples if r[0] == case])
            for case in ["exact", "resolve20", "semantic"]
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--subjects", type=int, default=100000)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--workers", choices=("threads", "processes", "both"), default="processes")
    args = parser.parse_args()
    if not 2000 <= args.subjects <= 100000 or not 1 <= args.rounds <= 20:
        parser.error("2000..100000 subjects and 1..20 rounds")
    for name in (
        "ASSETS_COSTS",
        "ASSETS_SEARCH_WORKERS",
        "ASSETS_RETRIEVAL_MODEL",
        "ASSETS_SEARCH_ANN",
    ):
        os.environ.pop(name, None)
    tokens = [secrets.token_hex(32) for _ in range(30)]
    with tempfile.TemporaryDirectory(prefix="assets-load-", dir="/tmp") as folder:
        root = Path(folder)
        reserve(root, 1_200_000_000 + args.subjects * 28000)
        pg(
            "initdb",
            "-D",
            root / "pg",
            "-U",
            "owner",
            "-A",
            "trust",
            "--no-locale",
            "-E",
            "UTF8",
            "-c",
            "fsync=off",
            "-c",
            "wal_level=minimal",
            "-c",
            "max_wal_senders=0",
            "-c",
            "max_wal_size=192MB",
            "-c",
            "autovacuum=off",
            "-c",
            "full_page_writes=off",
            "-c",
            "min_wal_size=32MB",
        )
        with cluster(root) as (owner, runtime):
            os.environ.update(
                ASSETS_HOME=folder,
                ASSETS_DATABASE_URL=runtime,
                ASSETS_OCR="off",
                ASSETS_SIGNING_KEY=secrets.token_hex(32),
            )
            fixture = fixtures(owner, root, args.subjects, tokens)
            print(json.dumps(fixture), flush=True)
            failed = False
            modes = ["threads", "processes"] if args.workers == "both" else [args.workers]
            for mode in modes:
                with serve() as client:
                    measurement = measure(client, tokens, args.subjects, args.rounds, mode)
                    print(
                        json.dumps(
                            {
                                "time": datetime.now(UTC).isoformat(),
                                "fixture": fixture,
                                **measurement,
                            }
                        ),
                        flush=True,
                    )
                failed |= measurement["completedJobs"] != 10 or any(
                    group["failures"] for group in measurement["http"].values()
                )
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
