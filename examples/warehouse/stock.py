from dataclasses import dataclass


@dataclass(frozen=True)
class Stock:
    on_hand: int
    reserved: int


def stock_limit() -> int:
    return _stock_limit()


def _stock_limit() -> int:
    return 2147483647


def available(current: Stock) -> int:
    return current.on_hand - current.reserved


def receive(current: Stock, units: int) -> Stock | None:
    if units > _stock_limit() - current.on_hand:
        return None
    return Stock(current.on_hand + units, current.reserved)


def reserve(current: Stock, units: int) -> Stock | None:
    if units > current.on_hand - current.reserved:
        return None
    return Stock(current.on_hand, current.reserved + units)


def release(current: Stock, units: int) -> Stock | None:
    if units > current.reserved:
        return None
    return Stock(current.on_hand, current.reserved - units)


def dispatch(current: Stock, units: int) -> Stock | None:
    if units > current.reserved:
        return None
    return Stock(current.on_hand - units, current.reserved - units)
