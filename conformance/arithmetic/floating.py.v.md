# FloatingArithmetic

## Permissions

- Only: `pure`

## Behavior

### `half(value: f64) -> f64`

- Given `-1000.0 <= value <= 1000.0`
- Returns `result == value / 2.0`

| value | returns |
| --- | --- |
| -0.25 | -0.125 |
| 1.5 | 0.75 |

### `sorts_after_zero(value: f64) -> bool`

- Returns `result == value > 0.0`

| value | returns |
| --- | --- |
| -0.0 | false |
| 0.125 | true |
