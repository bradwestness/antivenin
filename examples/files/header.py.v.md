# files/header

Check that a payload starts with the expected byte signature.

## Permissions
- Only: `pure`

## Behavior
### `has_header(payload: bytes, *, prefix: bytes = b"VM") -> bool`
- Returns `result == starts_with(payload, prefix)`

#### Case: binary header
- `payload`: `@file("fixtures/header.bin")`
- `returns`: `true`

#### Case: empty payload
- `payload`: `@file("fixtures/empty.bin")`
- `returns`: `false`

#### Case: Markdown fence preserves the raw bytes
- `payload`:
```text
VM header
with a second line
```
- `returns`: `true`

#### Case: empty fence
- `payload`:
```text
```
- `returns`: `false`
