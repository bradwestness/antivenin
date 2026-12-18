from . import counter
from .counter import Counter


def advance(current: Counter, amount: int) -> Counter:
    return counter.increment(current, amount)


def maybe_copy(current: Counter | None) -> Counter | None:
    return counter.copy_counter(current)
