# polls/eligibility

A poll accepts one ballot from an eligible account during its voting window.
The opening instant is included. The closing instant is excluded. Times are
integer microseconds on the same clock.

## Permissions

- Only: `pure`

## Behavior

### `can_cast_ballot(opens_at: int, closes_at: int, *, now: int, already_voted: bool = False) -> bool`

- Given `opens_at < closes_at`
- Returns `result == (opens_at <= now and now < closes_at and not already_voted)`

| opens_at | closes_at | now | already_voted | returns |
| -------- | --------- | --- | ------------- | ------- |
| 10       | 20        | 9   |               | false   |
| 10       | 20        | 10  |               | true    |
| 10       | 20        | 19  | false         | true    |
| 10       | 20        | 20  |               | false   |
| 10       | 20        | 21  |               | false   |
| 10       | 20        | 15  | true          | false   |
| 10       | 11        | 10  | false         | true    |
