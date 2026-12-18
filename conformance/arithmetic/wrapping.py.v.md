# WrappingArithmetic

## Permissions

- Only: `pure`

## Limits

- Overflow: bv

## Behavior

### `increment(value: i32) -> i32`

- Returns `result == value + 1`

| value | returns |
| --- | --- |
| -2147483648 | -2147483647 |
| 2147483647 | -2147483648 |

### `low_byte(value: i32) -> i32`

- Returns `result == (value & 255)`

| value | returns |
| --- | --- |
| -1 | 255 |
| 256 | 0 |
