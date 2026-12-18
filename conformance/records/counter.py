from dataclasses import dataclass


@dataclass(frozen=True)
class Counter:
    value: int


def increment(c: Counter, delta: int) -> Counter:
    if delta > 1000 - c.value:
        return Counter(1000)
    return Counter(value=c.value + delta)


def copy_counter(source: Counter | None) -> Counter | None:
    return None if source is None else Counter(source.value)


def same_count(left: Counter, right: Counter) -> bool:
    return left == right
