# transit/tariff

The fare engine accepts a tariff whose price per trip stays between 250 and
500 cents for a trip covering one to three zones.

## Interface

### `price(zones: int) -> int`

- Given `1 <= zones <= 3`
- Returns `250 <= result <= 500`
