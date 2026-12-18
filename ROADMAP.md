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

- Make virtual path proofs practical for alphanumeric IDs on supported Z3
  versions. Passing `key` directly to `fs_read(key)` in the delivery policy
  with `1 <= len(key) <= 64 and is_ascii_alphanumeric(key)` times out at
  `proof` on Z3 4.13.3. The expected verdict is `ok`.

## Later

No items queued.
