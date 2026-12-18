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

### `beyond_integer(value: f64, threshold: int) -> bool`

- Returns `result == value > threshold`

| value | threshold | returns |
| --- | --- | --- |
| 9007199254740992.0 | 9007199254740993 | false |
| 9007199254740996.0 | 9007199254740995 | true |

### `remainder(value: f64, divisor: f64) -> f64`

- Given `divisor != 0.0`
- Given `-100.0 <= value <= 100.0 and -100.0 <= divisor <= 100.0`
- Returns `result == value % divisor`

| value | divisor | returns |
| --- | --- | --- |
| 7.0 | 4.0 | 3.0 |
| -7.0 | 4.0 | 1.0 |
| 7.0 | -4.0 | -1.0 |
| -7.0 | -4.0 | -3.0 |

### `nan_value() -> f64`

#### Simulate (2 seeds, seed_start: 7)
- `not (nan_value() == nan_value())`
