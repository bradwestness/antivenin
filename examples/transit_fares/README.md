# Transit fare capping

Calculate daily fares from a CSV batch of trips. Each trip has a rider ID and
covers one to three zones. The standard tariff charges 250, 375, or 500 cents
per trip. The daily cap defaults to 650 cents per rider.

```bash
python3 -m examples.transit_fares examples/transit_fares/trips.csv
```

```json
{"rider": "alex", "total_cents": 625}
{"rider": "mika", "total_cents": 650}
```

Use `--cap` to override the daily cap in cents, or `-` to read the trip batch
from stdin. The CLI validates each trip before applying its fare and emits the
statement only after accepting every row.

The fare engine proves its upper bound under the package's checked arithmetic
mode. Its dependency is the tariff interface, which promises a price between
250 and 500 cents. The binding selects the standard tariff and proves that it
refines the interface. A closed-world topology checks the dependency graph
used by the engine. The adapter maintains each rider's running total inside
the verified domain. [Fare contract](fare.py.v.md) · [Tariff interface](tariff.py.v.md)

```bash
uv run antivenin verify examples/transit_fares --json
uv run pytest examples/transit_fares -q
```
