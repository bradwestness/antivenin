# transit/standard_tariff

## Implements

- `transit/tariff`

## Behavior

### `price(zones: int) -> int`

- Given `1 <= zones <= 3`
- Returns `result == 250 + (zones - 1) * 125`

| zones | returns |
| --- | --- |
| 1 | 250 |
| 2 | 375 |
| 3 | 500 |
