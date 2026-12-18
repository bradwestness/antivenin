# Roadmap

Forward-looking priorities for **Antivenin** in **Now / Next / Later** order.
Shipped items move to [CHANGELOG.md](CHANGELOG.md).

## Now

- Support optional-value narrowing in Python short-circuit guards. For
  `status: int | None`, `if status is None or status >= 500: return True`
  currently fails at `check` with `Expected int, got int | None`. It should
  verify against the same contract as the version with separate guards.
  [Delivery example](examples/delivery/dispatch.py)

## Next

No items queued.

## Later

No items queued.
