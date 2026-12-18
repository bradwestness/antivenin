# Core/Counter

## Permissions

- Only: `pure`

## Constants

- `MAX_COUNT = 1000`

## Invariants

- `Counter`: `0 <= value <= MAX_COUNT`

## Limits

- Overflow: checked

## Behavior

### `increment(c: Counter, delta: int) -> Counter`

- Given `delta >= 0`
- Returns `result.value >= c.value`
- When `c.value + delta <= MAX_COUNT`, returns `result.value == c.value + delta`

| c | delta | returns |
| --- | --- | --- |
| Counter { value: 10 } | 5 | Counter { value: 15 } |
| { value: 995 } | 20 | Counter(1000) |
| Counter(1000) | 9223372036854775807 | { value: 1000 } |

#### Fuzz (25 runs, `v`: int(0..=1000), `d`: int(0..=50))
- `increment(Counter { value: v }, d).value >= v`

### `copy_counter(source: Counter | None) -> Counter | None`

- Returns `source is None implies result is None`
- Returns `result is Some implies 0 <= unwrap(result).value <= MAX_COUNT`

| source | returns |
| --- | --- |
| None | None |
| Counter(8) | Counter(8) |
