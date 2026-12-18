# quotes/capped_quote

## Permissions
- Only: `pure`

## Implements
- `quotes/quote_policy`

## Behavior
### `quote(cents: int, *, limit: int) -> int`
- Given `cents >= 0 and limit >= 0`
- Returns `result >= 0`

| cents | limit | returns |
| ----- | ----- | ------- |
| 10    | 25    | 10      |
| 30    | 25    | 25      |
