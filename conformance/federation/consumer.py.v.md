# federation/consumer

## Permissions

- Only: `pure`

## Imports

- `fees` from `fees.rs.v.md` (allow: `pure`)

## Topology

```mermaid
flowchart LR
  federation/consumer -->|pure| federation/fees
```

## Behavior

### `has_charge(cents: int) -> bool`

- Returns `result == cents > 0`
