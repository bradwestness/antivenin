"""Send a spooled webhook event and persist a receipt scoped to its endpoint."""

import argparse
import re
import sqlite3
import sys
from contextlib import closing
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from .dispatch import deliver

EVENT_ID = re.compile(r"[A-Za-z0-9]{1,64}")
PAYLOAD_LIMIT = 1024 * 1024
EXIT_CODES = {"delivered": 0, "already_sent": 0, "retry": 1, "missing": 2, "rejected": 2}


class Webhook:
    def __init__(self, endpoint: SplitResult, key: str):
        self.endpoint = endpoint
        self.key = key
        self.last_status: int | None = None

    def request(self, method: str, url: str, body: bytes) -> bytes | None:
        if url != self.endpoint.geturl():
            raise ValueError("request URL differs from the configured endpoint")
        self.last_status = None
        endpoint = self.endpoint
        connection_type = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
        target = endpoint.path or "/"
        if endpoint.query:
            target += "?" + endpoint.query
        headers = {"Content-Type": "application/octet-stream", "Idempotency-Key": self.key}
        with closing(connection_type(endpoint.hostname, endpoint.port, timeout=3.0)) as connection:
            try:
                connection.request(method, target, body=body, headers=headers)
                with connection.getresponse() as response:
                    self.last_status = response.status
            except (OSError, HTTPException):
                return None
        return b""

    def status(self) -> int | None:
        return self.last_status


def endpoint_url(raw: str) -> SplitResult:
    endpoint = urlsplit(raw)
    if endpoint.scheme not in {"http", "https"} or endpoint.hostname is None:
        raise ValueError("expected an absolute HTTP or HTTPS endpoint")
    if endpoint.username is not None or endpoint.fragment:
        raise ValueError("endpoint must omit credentials and fragments")
    if endpoint.port == 0:
        raise ValueError("endpoint port must be positive")
    return endpoint


def resolve_path(path: Path) -> Path:
    try:
        return path.resolve(strict=True)
    except RuntimeError as error:
        raise ValueError(f"cannot resolve {path}") from error


def read_event(spool: Path, key: str) -> bytes | None:
    try:
        path = resolve_path(spool / key)
        if path.parent != spool or not path.is_file():
            raise ValueError("event must be a regular file within the spool")
        with path.open("rb") as source:
            payload = source.read(PAYLOAD_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(payload) > PAYLOAD_LIMIT:
        raise ValueError("event payload exceeds 1 MiB")
    return payload


def send(spool: Path, database: Path, key: str, endpoint: SplitResult) -> tuple[str, list[bytes]]:
    url = endpoint.geturl()
    transport = Webhook(endpoint, key)
    audit: list[bytes] = []
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS receipts ("
            "endpoint TEXT, event TEXT, receipt BLOB, PRIMARY KEY (endpoint, event))"
        )

        def receipt(event: str) -> bytes | None:
            row = connection.execute(
                "SELECT receipt FROM receipts WHERE endpoint = ? AND event = ?", (url, event)
            ).fetchone()
            return None if row is None else row[0]

        def mark_sent(event: str, value: bytes) -> None:
            connection.execute("INSERT INTO receipts VALUES (?, ?, ?)", (url, event, value))

        def read_spooled_file(path: str) -> bytes | None:
            if path != "event":
                raise ValueError("the delivery filesystem exposes only the selected event")
            return read_event(spool, key)

        status = deliver(
            key,
            url,
            db_get=receipt,
            db_put=mark_sent,
            fs_read=read_spooled_file,
            http_request=transport.request,
            http_status=transport.status,
            write_stdout=audit.append,
        )
    return status, audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deliver one webhook from a local spool.")
    parser.add_argument("--spool", required=True, type=Path)
    parser.add_argument("--db", required=True, type=Path, help="SQLite receipt database")
    parser.add_argument("--url", required=True)
    parser.add_argument("event", help="spool filename, 1–64 ASCII letters or digits")
    args = parser.parse_args(argv)
    if EVENT_ID.fullmatch(args.event) is None:
        parser.error("event must contain 1–64 ASCII letters or digits")
    try:
        spool = resolve_path(args.spool)
        if not spool.is_dir():
            raise ValueError("spool must be a directory")
        status, audit = send(spool, args.db, args.event, endpoint_url(args.url))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"delivery: {error}", file=sys.stderr)
        return 2
    if audit:
        sys.stdout.write(b"".join(audit).decode("ascii"))
    else:
        print(status)
    return EXIT_CODES[status]


if __name__ == "__main__":
    raise SystemExit(main())
