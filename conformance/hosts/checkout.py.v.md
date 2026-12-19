# Checkout

## Permissions

- Only: `alloc, db, fs, http, io, clock, rng`

## Constants

- `LOW_ROLL = 1`

## Behavior

### `pay(key: str, *, db_get: Callable[[str], bytes | None], db_put: Callable[[str, bytes], None], fs_read: Callable[[str], bytes | None], fs_write: Callable[[str, bytes], None], http_request: Callable[[str, str, bytes], bytes | None], http_status: Callable[[], int | None], write_stdout: Callable[[bytes], None]) -> bytes`

- Given `not is_empty(key)`
- Returns `len(result) >= 2`

#### Scenario: a paid order leaves its receipt in virtual storage
- Given `db["order"] = 'unpaid'`
- Given `fs["receipts/order"] is absent`
- Given `http POST "https://pay.test/charge" -> 200 'receipt'`
- When `pay("order")`
- Then `returns contains "paid"`
- Then `db["order"] == "paid"`
- Then `fs["receipts/order"] == "receipt"`
- Then `http POST "https://pay.test/charge" was called with 'unpaid'`
- Then `http GET "https://pay.test/charge" was not called`
- Then `stdout == "paid"`
- When `pay("order")`
- Then `returns == "already paid"`
- Then `stdout == ""`

#### Scenario: a timeout leaves the order unchanged
- Given `db["order"] = "unpaid"`
- Given `http POST "https://pay.test/charge" -> timeout`
- When `pay("order")`
- Then `returns == "timeout"`
- Then `db["order"] == "unpaid"`
- Then `fs["receipts/order"] is absent`
- Then `http POST "https://pay.test/charge" was called`

#### Simulate (3 seeds, seed_start: 41)
- Given `db["order"] = "unpaid"`
- Given `fs["receipts/order"] is absent`
- Given `http POST "https://pay.test/charge" -> 200 "receipt"`
- `pay("order") == "paid"`

### `roll(minimum: int, *, rand_int: Callable[[int, int], int]) -> int`

- Given `minimum <= 10`
- Returns `minimum <= result <= 10`

#### Fuzz (2 runs, `minimum`: int(LOW_ROLL..=10))
- `result >= minimum`
