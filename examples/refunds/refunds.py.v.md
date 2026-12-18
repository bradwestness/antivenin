# shop/refunds

A refund is eligible if it is positive and fits within the remaining captured balance.

## Permissions

- Only: `pure`

## Behavior

### `can_refund(amount_cents: int, *, captured_cents: int, refunded_cents: int = 0) -> bool`

- Given `0 <= refunded_cents <= captured_cents`
- Returns `result == (amount_cents > 0 and amount_cents <= captured_cents - refunded_cents)`

| amount_cents | captured_cents | refunded_cents | returns |
| ------------ | -------------- | -------------- | ------- |
| 500          | 1000           |                | true    |
| 1500         | 1000           | 0              | false   |
| 0            | 1000           | 0              | false   |
| 400          | 1000           | 500            | true    |
