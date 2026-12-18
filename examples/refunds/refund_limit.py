"""Select the configured refund limit for an order."""


def refund_limit(default_limit_cents: int, *, override_cents: int | None = None) -> int:
    return _choose_limit(override_cents, fallback=default_limit_cents)


def _choose_limit(candidate: int | None, /, *, fallback: int) -> int:
    if candidate is None:
        return fallback
    return candidate
