"""Deliver through injected ports and record a receipt only on acceptance."""

from collections.abc import Callable


def deliver(
    key: str,
    url: str,
    *,
    db_get: Callable[[str], bytes | None],
    db_put: Callable[[str, bytes], None],
    fs_read: Callable[[str], bytes | None],
    http_request: Callable[[str, str, bytes], bytes | None],
    http_status: Callable[[], int | None],
    write_stdout: Callable[[bytes], None],
) -> str:
    if db_get(key) is not None:
        return "already_sent"
    payload = fs_read("event")
    if payload is None:
        return "missing"
    if http_request("POST", url, payload) is None:
        return "retry"
    status = http_status()
    if status is None:
        return "retry"
    if status == 408 or status == 429 or 500 <= status <= 599:
        return "retry"
    if 200 <= status <= 299:
        db_put(key, b"sent")
        write_stdout(b"delivered\n")
        return "delivered"
    return "rejected"
