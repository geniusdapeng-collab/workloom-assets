"""Command-line batch client. No database connection or local executor."""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature

from .client import Client, cache_file, private_directory, retry_key, verify
from .core import Problem, require, uid


def execute(client, entry):
    command = entry["command"]
    key = retry_key(entry["key"]) if "key" in entry else uid("cli")
    if command == "upload":
        return client.upload(entry["file"], entry["origin"], key)
    if command == "verify":
        return verify(entry["bundle"], client.key or client.call("me")["publicKey"])
    if command == "fetch":
        folder = private_directory(entry["directory"])
        manifest, decision, files = client.fetch(
            entry["bundle"], entry["useId"], entry["action"], key
        )
        for item, data in files:
            cache_file(folder, item["sha256"], data)
        return {
            "manifest": manifest,
            "decisionId": decision["decisionId"],
            "files": [x["sha256"] for x, _ in files],
        }
    return client.call(command, entry.get("body"), key, entry.get("etag"))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="WorkLoom Assets · HTTP client")
    parser.add_argument("command", help="API path under v1, batch, upload, verify, or fetch")
    parser.add_argument("--json", help="Read JSON from file, - for stdin")
    parser.add_argument("--key", help="Stable retry key")
    parser.add_argument("--etag")
    args = parser.parse_args()
    client = None
    try:
        client = Client()
        body = (
            json.loads(sys.stdin.read() if args.json == "-" else Path(args.json).read_text())
            if args.json
            else None
        )
        if args.command == "batch":
            require(
                isinstance(body, list)
                and body
                and all(
                    isinstance(row, dict)
                    and isinstance(row.get("command"), str)
                    and retry_key(row.get("key"))
                    for row in body
                ),
                "KEY",
                "为批次中的每一行指定稳定 key",
            )
            entries = body
        else:
            payload = body if args.command in ("upload", "fetch", "verify") else {"body": body}
            entries = [
                {
                    **payload,
                    "key": retry_key(args.key) if args.key is not None else uid("cli"),
                    "command": args.command,
                    "etag": args.etag,
                }
            ]
        for row in entries:
            print(json.dumps({"key": row["key"]}, ensure_ascii=False), file=sys.stderr, flush=True)
            print(json.dumps(execute(client, row), ensure_ascii=False), flush=True)
    except (
        Problem,
        KeyError,
        TypeError,
        ValueError,
        InvalidSignature,
        OSError,
        httpx.HTTPError,
    ) as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__)}), file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        if client is not None:
            client.http.close()


if __name__ == "__main__":
    main()
