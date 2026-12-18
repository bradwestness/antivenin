# quotes/quote_policy

## Permissions
- Only: `pure`

## Interface
### `quote(cents: int, *, limit: int) -> int`
- Given `cents >= 0 and limit >= 0`
- Returns `0 <= result <= limit and result <= cents`
