# Lending service

[`checkout.py`](checkout.py) accepts ordinary Python callables for a clock and a
key-value store. The [verified specification](checkout.py.v.md) exercises the
service with a virtual clock and database. One scenario advances the same clock
across three calls and checks the stored expiration after each call. A second
scenario begins with a fresh database and checks that a zero-duration request
leaves it empty.

```bash
uv run antivenin verify examples/lending --json
uv run pytest examples/lending -q
```

The report counts the two deterministic scenarios and three simulation seeds
separately from Z3 proofs. The first seed is replayed to check its returns and
virtual host usage. At runtime, the application can pass a clock function and
ordinary storage methods such as a dictionary's `get` and `__setitem__`.
