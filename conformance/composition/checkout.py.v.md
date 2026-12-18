# checkout/service

## Permissions

- Only: `pure`

## Imports

- `gateway` from `gateway.py.v.md`

## Bindings

- `checkout/gateway` = `checkout/pricing`

## Topology

```mermaid
flowchart LR
  checkout/service -->|pure| checkout/gateway
  checkout/gateway -->|pure| checkout/pricing
```

## Behavior

### `charge(cents: int) -> int`

- Given `cents >= 0`
- Returns `result > cents`

| cents | returns |
| --- | --- |
| 0 | 1 |
| 99 | 100 |
