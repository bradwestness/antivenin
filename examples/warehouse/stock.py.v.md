# Warehouse/Stock

`Stock` represents one SKU's physical units and the units held for orders.
The stock limit applies both to receipt capacity and to persisted counts.

## Permissions

- Only: `pure`

## Constants

- `MAX_UNITS = 2147483647`

## Limits

- Overflow: checked

## Invariants

- `Stock`: `0 <= reserved <= on_hand <= MAX_UNITS`

## Behavior

### `stock_limit() -> int`

- Returns `result == MAX_UNITS`

### `available(current: Stock) -> int`

- Returns `result == current.on_hand - current.reserved`

### `receive(current: Stock, units: int) -> Stock | None`

Reject a receipt that would exceed the stock limit.

- Given `0 < units <= MAX_UNITS`
- Returns `(result is None) == (units > MAX_UNITS - current.on_hand)`
- Returns `result is Some implies (unwrap(result).on_hand == current.on_hand + units and unwrap(result).reserved == current.reserved)`

| current | units | returns |
| --- | --- | --- |
| Stock(4, 2) | 3 | Stock(7, 2) |
| Stock(2147483646, 0) | 1 | Stock(2147483647, 0) |
| Stock(2147483647, 0) | 1 | None |

### `reserve(current: Stock, units: int) -> Stock | None`

Only unreserved units are available for a new order.

- Given `0 < units <= MAX_UNITS`
- Returns `(result is None) == (units > current.on_hand - current.reserved)`
- Returns `result is Some implies (unwrap(result).on_hand == current.on_hand and unwrap(result).reserved == current.reserved + units)`

| current | units | returns |
| --- | --- | --- |
| Stock(5, 0) | 2 | Stock(5, 2) |
| Stock(5, 2) | 3 | Stock(5, 5) |
| Stock(5, 0) | 6 | None |

### `release(current: Stock, units: int) -> Stock | None`

Cancel a hold and put the units back into available stock.

- Given `0 < units <= MAX_UNITS`
- Returns `(result is None) == (units > current.reserved)`
- Returns `result is Some implies (unwrap(result).on_hand == current.on_hand and unwrap(result).reserved == current.reserved - units)`

| current | units | returns |
| --- | --- | --- |
| Stock(5, 3) | 3 | Stock(5, 0) |
| Stock(5, 3) | 4 | None |

### `dispatch(current: Stock, units: int) -> Stock | None`

Ship held units. Any units available to other orders stay available.

- Given `0 < units <= MAX_UNITS`
- Returns `(result is None) == (units > current.reserved)`
- Returns `result is Some implies (unwrap(result).on_hand == current.on_hand - units and unwrap(result).reserved == current.reserved - units)`

| current | units | returns |
| --- | --- | --- |
| Stock(5, 3) | 2 | Stock(3, 1) |
| Stock(5, 3) | 4 | None |
