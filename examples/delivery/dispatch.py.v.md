# delivery/dispatch

Attempt delivery of a spooled event. The receipt store records successful
deliveries by event ID. For each attempt the filesystem port exposes
the selected spool entry at the virtual path `event`.

## Behavior

### `deliver(key: str, url: str, *, db_get: Callable[[str], bytes | None], db_put: Callable[[str, bytes], None], fs_read: Callable[[str], bytes | None], http_request: Callable[[str, str, bytes], bytes | None], http_status: Callable[[], int | None], write_stdout: Callable[[bytes], None]) -> str`

- Given `1 <= len(key) <= 64 and is_ascii_alphanumeric(key) and not is_empty(url)`
- Returns `result == "already_sent" or result == "missing" or result == "retry" or result == "delivered" or result == "rejected"`

#### Scenario: accepted event leaves a receipt and its next attempt skips delivery

- Given `fs["event"] = "order placed"`
- Given `db["order7"] is absent`
- Given `http POST "https://hooks.test/events" -> 202 ""`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "delivered"`
- Then `db["order7"] == "sent"`
- Then `fs["event"] == "order placed"`
- Then `http POST "https://hooks.test/events" was called with "order placed"`
- Then `stdout == "delivered\n"`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "already_sent"`
- Then `stdout == ""`

#### Scenario: an existing receipt skips the HTTP call

- Given `db["order7"] = "sent"`
- Given `fs["event"] = "order placed"`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "already_sent"`
- Then `http POST "https://hooks.test/events" was not called`

#### Scenario: missing event leaves the receipt store unchanged

- Given `fs["event"] is absent`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "missing"`
- Then `db["order7"] is absent`
- Then `http POST "https://hooks.test/events" was not called`

#### Scenario: timeout keeps the payload available for retry

- Given `fs["event"] = "order placed"`
- Given `http POST "https://hooks.test/events" -> timeout`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "retry"`
- Then `db["order7"] is absent`
- Then `fs["event"] == "order placed"`
- Then `http POST "https://hooks.test/events" was called`

#### Scenario: rate limiting leaves the event pending

- Given `fs["event"] = "order placed"`
- Given `http POST "https://hooks.test/events" -> 429 ""`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "retry"`
- Then `db["order7"] is absent`

#### Scenario: client rejection leaves the event for inspection

- Given `fs["event"] = "order placed"`
- Given `http POST "https://hooks.test/events" -> 422 ""`
- When `deliver("order7", "https://hooks.test/events")`
- Then `returns == "rejected"`
- Then `db["order7"] is absent`
- Then `stdout == ""`

#### Simulate (3 seeds, seed_start: 7)

- Given `fs["event"] = "order placed"`
- Given `http POST "https://hooks.test/events" -> 204 ""`
- `deliver("order7", "https://hooks.test/events") == "delivered"`
