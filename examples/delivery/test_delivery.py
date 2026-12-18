import sqlite3
from collections import deque
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from .__main__ import main


def test_http_retry_then_acceptance_persists_a_receipt_and_prevents_a_duplicate(tmp_path, capsys):
    spool = tmp_path / "spool"
    spool.mkdir()
    payload = b'{"event":"order placed"}'
    (spool / "order7").write_bytes(payload)
    database = tmp_path / "receipts.db"
    statuses = deque([422, 503, 204])
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            received.append((self.path, self.headers["Idempotency-Key"], self.rfile.read(size)))
            self.send_response(statuses.popleft() if statuses else 409)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}/events?source=spool"
            base = ["--spool", str(spool), "--db", str(database), "--url", endpoint]
            assert main([*base, "missing"]) == 2
            assert main([*base, "order7"]) == 2
            assert main([*base, "order7"]) == 1
            with closing(sqlite3.connect(database)) as connection:
                assert connection.execute("SELECT count(*) FROM receipts").fetchone() == (0,)
            assert main([*base, "order7"]) == 0
            assert main([*base, "order7"]) == 0
        finally:
            server.shutdown()
            thread.join(timeout=5)

    assert received == [("/events?source=spool", "order7", payload)] * 3
    assert (spool / "order7").read_bytes() == payload
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT * FROM receipts").fetchall() == [
            (endpoint, "order7", b"sent"),
        ]
    assert capsys.readouterr().out.splitlines() == [
        "missing",
        "rejected",
        "retry",
        "delivered",
        "already_sent",
    ]


@pytest.mark.parametrize("circular_path", ["spool", "event"])
def test_circular_spool_path_reports_local_error(tmp_path, capsys, circular_path):
    spool = tmp_path / "spool"
    if circular_path == "spool":
        spool.symlink_to(spool.name)
    else:
        spool.mkdir()
        (spool / "order7").symlink_to("order7")

    result = main(
        [
            "--spool",
            str(spool),
            "--db",
            str(tmp_path / "receipts.db"),
            "--url",
            "http://127.0.0.1:9/events",
            "order7",
        ]
    )

    assert result == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("delivery: ")
