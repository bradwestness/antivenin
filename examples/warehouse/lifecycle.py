from dataclasses import dataclass
from enum import Enum

from . import stock
from .stock import Stock


class OrderState(Enum):
    Pending = 0
    Reserved = 1
    Shipped = 2
    Cancelled = 3


class OrderEvent(Enum):
    Reserve = 0
    Ship = 1
    Cancel = 2


@dataclass(frozen=True)
class Applied:
    state: OrderState


@dataclass(frozen=True)
class Rejected:
    reason: int


TransitionResult = Applied | Rejected


def _next_state(state: OrderState, event: OrderEvent) -> OrderState | None:
    if state == OrderState.Pending and event == OrderEvent.Reserve:
        return OrderState.Reserved
    if state == OrderState.Reserved and event == OrderEvent.Ship:
        return OrderState.Shipped
    if event == OrderEvent.Cancel and (state == OrderState.Pending or state == OrderState.Reserved):
        return OrderState.Cancelled
    return None


def step_order(*, state: OrderState, event: OrderEvent) -> TransitionResult:
    target = _next_state(state, event)
    if target is None:
        return Rejected(1)
    return Applied(target)


def is_terminal(*, state: OrderState) -> bool:
    return state == OrderState.Shipped or state == OrderState.Cancelled


def stock_after_event(
    current: Stock, units: int, *, state: OrderState, event: OrderEvent
) -> Stock | None:
    target = _next_state(state, event)
    if target is None:
        return None
    if target == OrderState.Reserved:
        return stock.reserve(current, units)
    if target == OrderState.Shipped:
        return stock.dispatch(current, units)
    if state == OrderState.Reserved:
        return stock.release(current, units)
    return current
