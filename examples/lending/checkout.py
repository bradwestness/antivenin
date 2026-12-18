"""A timed lending service with injected clock and storage ports."""

from collections.abc import Callable


def checkout(
    item_id: int,
    duration_ms: int,
    *,
    clock: Callable[[], int],
    load: Callable[[int], int | None],
    store: Callable[[int, int], None],
) -> bool:
    if duration_ms <= 0:
        return False
    now = clock()
    expiry = load(item_id)
    if expiry is not None:
        if now < expiry:
            return False
    store(item_id, now + duration_ms)
    return True
