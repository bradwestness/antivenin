# Core/Buffer

## Permissions

- Only: `pure`

## Behavior

### `first(values: list[int]) -> int`

- Given `len(values) > 0`
- Returns `result == load(values, 0)`
- Returns `forall(i, 0, len(values), load(values, i) == load(old(values), i))`

| values | returns |
| --- | --- |
| [10, 20] | 10 |
| [-3] | -3 |

#### Fuzz (4 runs, `values`: buf(1..=4, -3..=9))
- `result == load(values, 0)`

### `last_byte(values: bytes) -> int`

- Given `not is_empty(values)`
- Returns `result == load_u8(values, len(values) - 1)`

| values | returns |
| --- | --- |
| b"\x00\xff" | 255 |

#### Fuzz (4 runs, `values`: bytes(1..=8))
- `result == load_u8(values, len(values) - 1)`
