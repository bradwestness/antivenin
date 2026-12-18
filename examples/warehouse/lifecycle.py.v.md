# Warehouse/Lifecycle

An order holds stock from reservation until shipment or cancellation.

## Permissions

- Only: `pure`

## Imports

- `stock` from `stock.py.v.md`

## Topology

```mermaid
flowchart LR
    Warehouse/Lifecycle -->|pure| Warehouse/Stock
```

## Limits

- Overflow: checked

## Behavior

### `step_order(*, state: OrderState, event: OrderEvent) -> TransitionResult`

- When `state is Shipped or state is Cancelled`, returns `result is Rejected`

| state | event | returns |
| --- | --- | --- |
| Pending | Reserve | Applied(Reserved) |
| Pending | Ship | Rejected(1) |
| Reserved | Cancel | Applied(Cancelled) |
| Reserved | Ship | Applied(Shipped) |

#### State Machine

- Terminal check: `is_terminal`

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Reserved : Reserve
    Pending --> Cancelled : Cancel
    Reserved --> Cancelled : Cancel
    Reserved --> Shipped : Ship
    Cancelled --> [*]
    Shipped --> [*]
```

### `is_terminal(*, state: OrderState) -> bool`

- Returns `result == (state is Shipped or state is Cancelled)`

### `stock_after_event(current: Stock, units: int, *, state: OrderState, event: OrderEvent) -> Stock | None`

Compute the stock change for an order event. `None` means the event is invalid
in this state or the stock change cannot be applied.

- Given `0 < units <= 2147483647`
- When `state is Pending and event is Reserve`, returns `(result is None) == (units > current.on_hand - current.reserved)`
- When `state is Pending and event is Reserve`, returns `result is Some implies (unwrap(result).on_hand == current.on_hand and unwrap(result).reserved == current.reserved + units)`
- When `state is Pending and event is Cancel`, returns `result is Some and unwrap(result) == current`
- When `state is Reserved and (event is Cancel or event is Ship)`, returns `(result is None) == (units > current.reserved)`
- When `state is Reserved and event is Cancel`, returns `result is Some implies (unwrap(result).on_hand == current.on_hand and unwrap(result).reserved == current.reserved - units)`
- When `state is Reserved and event is Ship`, returns `result is Some implies (unwrap(result).on_hand == current.on_hand - units and unwrap(result).reserved == current.reserved - units)`
- When `state is Shipped or state is Cancelled or (state is Pending and event is Ship) or (state is Reserved and event is Reserve)`, returns `result is None`

| current | units | state | event | returns |
| --- | --- | --- | --- | --- |
| Stock(5, 3) | 3 | Pending | Reserve | None |
| Stock(5, 3) | 2 | Pending | Reserve | Stock(5, 5) |
| Stock(5, 3) | 2 | Pending | Cancel | Stock(5, 3) |
| Stock(5, 3) | 2 | Reserved | Cancel | Stock(5, 1) |
| Stock(5, 3) | 2 | Reserved | Ship | Stock(3, 1) |
| Stock(5, 3) | 4 | Reserved | Ship | None |
| Stock(5, 3) | 2 | Shipped | Cancel | None |

## Sequence: cancel a reservation and use the freed units

```mermaid
sequenceDiagram
    participant Clerk
    participant Warehouse
    Clerk->>Warehouse: step_order(state=Pending, event=Reserve)
    Warehouse-->>Clerk: Applied(Reserved)
    Clerk->>Warehouse: stock_after_event(Stock(5, 3), 2, state=Pending, event=Reserve)
    Warehouse-->>Clerk: Stock(5, 5)
    Clerk->>Warehouse: step_order(state=Reserved, event=Cancel)
    Warehouse-->>Clerk: Applied(Cancelled)
    Clerk->>Warehouse: stock_after_event(Stock(5, 5), 2, state=Reserved, event=Cancel)
    Warehouse-->>Clerk: Stock(5, 3)
    Clerk->>Warehouse: stock_after_event(Stock(5, 3), 2, state=Pending, event=Reserve)
    Warehouse-->>Clerk: Stock(5, 5)
```
