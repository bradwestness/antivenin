# checkout/typed

## Permissions
- Only: `pure`

## Imports
- `policy` from `policy.py.v.md`

## Bindings
- `checkout/policy` = `checkout/discounts::CappedDiscount`

## Behavior
### `subtotal(cents: int) -> int`
- Given `cents >= 0`
- Returns `0 <= result <= cents`

| cents | returns |
| --- | --- |
| 3 | 0 |
| 20 | 10 |
