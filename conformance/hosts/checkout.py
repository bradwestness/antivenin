from collections.abc import Callable


def pay(
    key: str,
    *,
    db_get: Callable[[str], bytes | None],
    db_put: Callable[[str, bytes], None],
    fs_read: Callable[[str], bytes | None],
    fs_write: Callable[[str, bytes], None],
    http_request: Callable[[str, str, bytes], bytes | None],
    http_status: Callable[[], int | None],
    write_stdout: Callable[[bytes], None],
) -> bytes:
    order = db_get(key)
    if order is None:
        return b"missing"
    if order == b"paid":
        return b"already paid"
    receipt = http_request("POST", "https://pay.test/charge", order)
    if receipt is None:
        return b"timeout"
    if http_status() != 200:
        return b"declined"
    if fs_read("receipts/order") is None:
        fs_write("receipts/order", receipt)
    db_put(key, b"paid")
    write_stdout(b"paid")
    return b"paid"


def roll(minimum: int, *, rand_int: Callable[[int, int], int]) -> int:
    return _draw(minimum, rand_int=rand_int)


def _draw(minimum: int, *, rand_int: Callable[[int, int], int]) -> int:
    lower = minimum if minimum <= 10 else 10
    return rand_int(lower, 10)
