from collections.abc import Callable


def lookup(key: int, *, load: Callable[[int], int | None]) -> int | None:
    return load(key)
