"""A dedicated, socket-only PostgreSQL instance for single-machine use and tests."""

import argparse
import os
import secrets
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from .core import bootstrap, migrate, require


def pg(tool, *args):
    path = str(Path(os.environ["PG_BIN"]) / tool) if os.getenv("PG_BIN") else shutil.which(tool)
    require(path, "POSTGRES_REQUIRED", "需安装 PostgreSQL 服务端工具或设置 PG_BIN")
    subprocess.run([path, *map(str, args)], check=True, stdout=subprocess.DEVNULL)


@contextmanager
def cluster(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(root.stat().st_mode & 0o077 == 0, "PRIVATE_PATH", "数据目录必须仅对当前用户可见")
    db = root / "pg"
    if not db.exists():
        pg("initdb", "-D", db, "-U", "owner", "-A", "trust", "--no-locale", "-E", "UTF8")
    with tempfile.TemporaryDirectory(prefix="assets-", dir="/tmp") as sock:
        pg(
            "pg_ctl",
            "-D",
            db,
            "-l",
            root / "database.log",
            "-o",
            f"-c listen_addresses='' -k {sock} -c unix_socket_permissions=0700",
            "-w",
            "start",
        )
        try:
            owner = make_conninfo(host=sock, user="owner", dbname="postgres")
            app = make_conninfo(host=sock, user="assets_app", dbname="postgres")
            with psycopg.connect(owner) as c:
                if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='assets_app'").fetchone():
                    c.execute("CREATE ROLE assets_app LOGIN")
            migrate(owner, "assets_app")
            yield owner, app
        finally:
            pg("pg_ctl", "-D", db, "-m", "fast", "-w", "stop")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=".local")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    root = Path(args.home).resolve()
    os.umask(0o077)
    with cluster(root) as (owner, app):
        with psycopg.connect(owner) as c:
            initial = c.execute("SELECT 1 FROM principal").fetchone() is None
        for name in ("admin", "signing"):
            f = root / (name + ".key")
            require(not f.is_symlink(), "KEY_PATH", "密钥文件不得为链接")
            if not f.exists():
                require(initial, "KEY_LOST", "已有工作区缺少密钥文件，请先从受控备份恢复")
                with f.open("x") as stream:
                    stream.write(secrets.token_hex(32))
            require(
                f.is_file() and f.stat().st_mode & 0o077 == 0, "KEY_PATH", "密钥仅允许本机用户读取"
            )
        token = (root / "admin.key").read_text().strip()
        if initial:
            bootstrap(owner, "local", "main", "owner", token)
        os.environ.update(
            ASSETS_DATABASE_URL=app,
            ASSETS_HOME=str(root),
            ASSETS_SIGNING_KEY=(root / "signing.key").read_text().strip(),
        )
        if args.demo:
            from .seed import demo

            demo(token)
        import sys

        worker = subprocess.Popen(
            [sys.executable, "-m", "assets.worker", "--tenant", "local", "--workspace", "main"],
            env={k: v for k, v in os.environ.items() if k != "ASSETS_SIGNING_KEY"},
            start_new_session=True,
        )
        try:
            import uvicorn

            print(
                f"WorkLoom Assets http://127.0.0.1:{args.port}  ·  本机管理员登录文件 {root / 'admin.key'}",
                flush=True,
            )
            uvicorn.run("assets.server:app", host="127.0.0.1", port=args.port, access_log=False)
        finally:
            worker.terminate()
            worker.wait(timeout=30)


if __name__ == "__main__":
    main()
