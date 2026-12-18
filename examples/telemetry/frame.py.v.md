# Telemetry/Frame

Decode one eight-byte telemetry frame. The first two bytes are `TM`, and the
third byte declares a five-byte body. The body contains an unsigned sensor ID,
an unsigned 16-bit sequence number, and a signed 16-bit reading in milliunits.
Both 16-bit fields are big-endian.

## Permissions

- Only: `pure`

## Invariants

- `Reading`: `0 <= sensor_id <= 255 and 0 <= sequence <= 65535 and -32768 <= milliunits <= 32767`

## Behavior

### `decode_frame(frame: bytes, /) -> Reading | None`

- Returns `(result is Some) == (len(frame) == 8 and starts_with(frame, b"TM") and load_u8(frame, 2) == 5)`
- Returns `result is Some implies unwrap(result).sensor_id == load_u8(frame, 3)`
- Returns `result is Some implies unwrap(result).sequence == 256 * load_u8(frame, 4) + load_u8(frame, 5)`
- Returns `result is Some and load_u8(frame, 6) < 128 implies unwrap(result).milliunits == 256 * load_u8(frame, 6) + load_u8(frame, 7)`
- Returns `result is Some and load_u8(frame, 6) >= 128 implies unwrap(result).milliunits == 256 * (load_u8(frame, 6) - 256) + load_u8(frame, 7)`

| frame | returns |
| --- | --- |
| b"TM\x05\x00\x00\x00\x00\x00" | Reading(0, 0, 0) |
| b"TM\x05\xff\xff\xff\x7f\xff" | Reading(255, 65535, 32767) |
| b"TM\x05\x07\x00\x01\x80\x00" | Reading(7, 1, -32768) |
| b"TM\x05\x07\x00\x01\xff\xff" | Reading(7, 1, -1) |
| b"XX\x05\x07\x00\x01\x00\x00" | None |
| b"TM\x04\x07\x00\x01\x00\x00" | None |
| b"TM\x05\x07\x00\x01\x00\x00\x00" | None |
| b"" | None |

#### Case: signed reading from a binary fixture

- `frame`: `@file("fixtures/negative.bin")`
- `returns`: `Reading(7, 258, -100)`

#### Case: truncated frame from a binary fixture

- `frame`: `@file("fixtures/truncated.bin")`
- `returns`: `None`

#### Fuzz (32 runs, `frame`: bytes(0..=16))

- `(result is Some) == (len(frame) == 8 and starts_with(frame, b"TM") and load_u8(frame, 2) == 5)`
