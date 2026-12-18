from collections.abc import Callable

from . import checkout


def ticket(minimum: int, *, rand_int: Callable[[int, int], int]) -> int:
    return checkout.roll(minimum, rand_int=rand_int)


def timestamp(*, clock: Callable[[], int]) -> int:
    return clock()
