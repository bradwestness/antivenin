# Core/Sequence

## Permissions

- Only: `pure`

## Behavior

### `add(value: int, amount: int = 1) -> int`

- Returns `result == value + amount`

#### Sequence: default argument

- Seed: 12

```mermaid
sequenceDiagram
  participant Caller
  participant Counter
  Caller->>Counter: add(4)
  Counter-->>Caller: 5
```

### `is_positive(value: int) -> bool`

- Returns `result == value > 0`

## Sequence: multi-call workflow

```mermaid
sequenceDiagram
  participant Caller
  participant Counter
  Caller->>Counter: add(-1, amount=2)
  Counter-->>Caller: 1
  Caller->>Counter: is_positive(1)
  Counter-->>Caller: true
  Note over Counter: stdout ""
```
