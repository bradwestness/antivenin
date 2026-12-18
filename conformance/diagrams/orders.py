from dataclasses import dataclass
from enum import Enum


class OrderState(Enum):
    Pending = 0
    Authorized = 1
    Shipped = 2
    Cancelled = 3


class OrderEvent(Enum):
    Authorize = 0
    Cancel = 1
    Ship = 2


@dataclass(frozen=True)
class Applied:
    state: OrderState


@dataclass(frozen=True)
class Rejected:
    reason: int


TransitionResult = Applied | Rejected


def step_order(*, state: OrderState, event: OrderEvent) -> TransitionResult:
    if state == OrderState.Pending and event == OrderEvent.Authorize:
        return Applied(OrderState.Authorized)
    if state == OrderState.Pending and event == OrderEvent.Cancel:
        return Applied(OrderState.Cancelled)
    if state == OrderState.Authorized and event == OrderEvent.Ship:
        return Applied(OrderState.Shipped)
    return Rejected(1)


def is_terminal(*, state: OrderState) -> bool:
    return state == OrderState.Shipped or state == OrderState.Cancelled
