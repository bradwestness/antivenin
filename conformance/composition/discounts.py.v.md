# checkout/discounts

## Permissions

- Only: `pure`

## Invariants

- `CappedDiscount`: `limit >= 0`

## Implements

- `NoDiscount` : `checkout/policy`
- `CappedDiscount` : `checkout/policy`

## Behavior

### `under_cap(cents: int) -> int`

- Given `cents >= 0`
- Returns `result == if cents <= 250 then cents else 250`

| cents | returns |
| --- | --- |
| 600 | 250 |
