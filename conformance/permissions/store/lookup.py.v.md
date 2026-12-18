# permissions/store/lookup

## Behavior
### `lookup(key: int, *, load: Callable[[int], int | None]) -> int | None`

#### Scenario: reads the seeded value

- Given `db[1] = 20`
- When `lookup(1)`
- Then `returns == 20`
