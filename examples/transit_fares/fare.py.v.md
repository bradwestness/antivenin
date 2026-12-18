# transit/fare

Apply a configured tariff to the rider's running total, charging at most
the remaining allowance under the daily cap.

## Imports

- `tariff` from `tariff.py.v.md`

## Bindings

- `transit/tariff` = `transit/standard_tariff`

## Topology

```mermaid
flowchart LR
  transit/fare -->|pure| transit/tariff
  transit/tariff -->|pure| transit/standard_tariff
```

## Behavior

### `add_trip(spent: int, zones: int, *, cap: int = 650) -> int`

- Given `1 <= zones <= 3`
- Given `0 <= spent <= cap <= 10000`
- Returns `spent <= result <= cap`
- Returns `result - spent <= 500`
- When `cap - spent <= 250`, returns `result == cap`
- When `cap - spent >= 250`, returns `result - spent >= 250`

| spent | zones | cap | returns |
| --- | --- | --- | --- |
| 0 | 1 | | 250 |
| 250 | 2 | | 625 |
| 375 | 1 | | 625 |
| 625 | 3 | | 650 |
| 650 | 1 | | 650 |
| 0 | 3 | 200 | 200 |
| 10000 | 2 | 10000 | 10000 |
