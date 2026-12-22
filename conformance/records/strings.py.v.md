# Core/Strings

## Permissions

- Only: `pure`

## Behavior

### `safe_segment(text: string) -> bool`

- Returns `result == (not is_empty(text) and is_ascii_printable(text) and not has_control_chars(text))`

| text | returns |
| --- | --- |
| "alpha-1" | true |
| "" | false |
| "bad\nline" | false |
| "é" | false |

### `check_tag(text: string) -> int`

- Returns `(is_ascii_alphanumeric(text) and not is_empty(text)) implies result >= 0`
- When `not (is_ascii_alphanumeric(text) and not is_empty(text))`, returns `result == -1`

#### Fuzz (3 runs, `text`: ascii(0..=8))
- `result == 0 or result == -1`
