# federation/fees

## Permissions

- Only: `pure`

## Behavior

### `total(cents: i64) -> i64`

- Given `0 <= cents <= 100000`
- Returns `result == cents + 1`

| cents | returns |
| --- | --- |
| 10 | 11 |
