# Core/CounterService

## Permissions

- Only: `pure`

## Imports

- `counter` from `counter.py.v.md`

## Behavior

### `advance(current: Counter, amount: int) -> Counter`

- Given `0 <= amount <= 1000`
- Returns `result.value >= current.value`

| current | amount | returns |
| --- | --- | --- |
| Counter(900) | 200 | Counter(1000) |

### `maybe_copy(current: Counter | None) -> Counter | None`

- Returns `current is None implies result is None`
- Returns `result is Some implies unwrap(result).value <= 1000`

| current | returns |
| --- | --- |
| None | None |
| Counter(400) | Counter(400) |
