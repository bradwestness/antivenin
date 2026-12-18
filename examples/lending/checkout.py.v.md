# lending/checkout

A checkout reserves an item until its deadline. The service reads an injected
clock and stores the deadline through injected key-value operations.

## Permissions

- Only: `clock, db`

## Behavior

### `checkout(item_id: int, duration_ms: int, *, clock: Callable[[], int], load: Callable[[int], int | None], store: Callable[[int, int], None]) -> bool`

#### Scenario: reserves an available item and allows checkout again at expiry

- Given `clock = "1970-01-01T00:00:00Z"`
- Given `db[7] is absent`
- When `checkout(7, 1000)`
- Then `returns == true`
- Then `db[7] == 1000`
- When `advance_clock(999ms)`
- When `checkout(7, 500)`
- Then `returns == false`
- Then `db[7] == 1000`
- When `advance_clock(1ms)`
- When `checkout(7, 500)`
- Then `returns == true`
- Then `db[7] == 1500`

#### Scenario: rejects a nonpositive duration without reserving the item

- Given `db[7] is absent`
- When `checkout(7, duration_ms=0)`
- Then `returns == false`
- Then `db[7] is absent`

#### Simulate (3 seeds, seed_start: 7)

- Given `clock = "1970-01-01T00:00:00Z"`
- Given `db[7] is absent`
- `checkout(7, 1000) == true`
- `checkout(7, 1000) == false`
