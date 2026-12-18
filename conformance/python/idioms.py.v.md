# Core/Python idioms

## Permissions

- Only: `pure`

## Behavior

### `limit() -> int`

- Returns `result == 10`

### `value(value: int) -> int`

- Returns `result == value + 10`

### `decode(payload: bytes) -> int`

- Given `len(payload) == 2`
- Returns `result == 256 * load_u8(payload, 0) + load_u8(payload, 1)`
- Returns `0 <= result <= 65535`

| payload | returns |
| --- | --- |
| b"\x01\x02" | 258 |
| b"\xff\xff" | 65535 |

### `decode_signed(payload: bytes) -> int`

- Given `len(payload) == 2`
- When `load_u8(payload, 1) < 128`, returns `result == load_u8(payload, 0) + 256 * load_u8(payload, 1)`
- When `load_u8(payload, 1) >= 128`, returns `result == load_u8(payload, 0) + 256 * (load_u8(payload, 1) - 256)`
- Returns `-32768 <= result <= 32767`

| payload | returns |
| --- | --- |
| b"\x00\x80" | -32768 |
| b"\xff\x7f" | 32767 |
