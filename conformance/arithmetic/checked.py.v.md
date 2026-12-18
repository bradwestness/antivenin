# CheckedArithmetic

## Permissions

- Only: `pure`

## Limits

- Overflow: checked

## Behavior

### `increment(value: i32) -> i32`

- Given `value < 2147483647`
- Returns `result == value + 1`

| value | returns |
| --- | --- |
| -2147483648 | -2147483647 |
| 2147483646 | 2147483647 |

### `divide(value: i64, divisor: i64) -> i64`

- Given `divisor != 0 and (value != -9223372036854775808 or divisor != -1)`
- Returns `result == value / divisor`

| value | divisor | returns |
| --- | --- | --- |
| -5 | 2 | -3 |
| 5 | -2 | -3 |
| -9223372036854775808 | 1 | -9223372036854775808 |
