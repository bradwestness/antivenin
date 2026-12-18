# Ticket

## Permissions

- Only: `alloc, db, fs, http, io, clock, rng`

## Imports

- `checkout` from `checkout.py.v.md`

## Behavior

### `ticket(minimum: int, *, rand_int: Callable[[int, int], int]) -> int`

- Given `minimum <= 10`

#### Scenario: the linked call uses the injected virtual random service
- Given `seed = -5`
- When `ticket(10)`
- Then `returns == 10`

### `timestamp(*, clock: Callable[[], int]) -> int`

#### Scenario: a UTC fractional instant rounds down to milliseconds
- Given `clock = "1970-01-01T00:00:00.123456+00:00"`
- When `timestamp()`
- Then `returns == 123`
