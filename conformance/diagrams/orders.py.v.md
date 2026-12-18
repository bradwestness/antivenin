# Orders/Lifecycle

Closed-world order fulfillment state machine and multi-step verification sequence.

## Permissions
- Only: `pure`

## Behavior

### `step_order(*, state: OrderState, event: OrderEvent) -> TransitionResult`

Applies an order lifecycle event, rejecting any transition out of a terminal state.

- When `tag(state) >= 3`, returns `result is Rejected`

| state | event | returns |
| --- | --- | --- |
| Pending | Authorize | Applied(Authorized) |
| Shipped | Cancel | Rejected(1) |

#### State Machine
- Terminal check: `is_terminal`

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Authorized : Authorize
    Pending --> Cancelled : Cancel
    Authorized --> Shipped : Ship
    Shipped --> [*]
    Cancelled --> [*]
```

### `is_terminal(*, state: OrderState) -> bool`

Returns `true` for terminal states (`Shipped`, `Cancelled`).

## Sequence: happy-path fulfillment
```mermaid
sequenceDiagram
    participant Client
    participant Orders
    Client->>Orders: step_order(state=Pending, event=Authorize)
    Orders-->>Client: Applied(Authorized)
    Client->>Orders: is_terminal(state=Authorized)
    Orders-->>Client: false
```
