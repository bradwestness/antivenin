# Warehouse fulfillment

Receive inventory, place single-SKU orders, and reserve, ship, or cancel them.
The CLI and SQLite store run on the Python standard library. Antivenin is a
development dependency for verifying the stock and order rules.

## Try the workflow

From the repository root, create a database and receive five widgets. Reserve
three widgets for one order, cancel it, then fulfill a second order for four.

```bash
warehouse_dir=$(mktemp -d)
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" init
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" receive widget 5
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" place A widget 3
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" reserve A
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" cancel A
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" place B widget 4
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" reserve B
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" ship B
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" stock widget
python3 -m examples.warehouse --db "$warehouse_dir/warehouse.db" order B
```

The last two commands print:

```text
widget: on hand=1, reserved=0, available=1
B: Shipped, sku=widget, units=4
```

## What the checks cover

The [stock contract](stock.py.v.md) proves that every returned stock record has
`0 <= reserved <= on_hand <= MAX_UNITS`. It also specifies how each operation
changes the two counts. Shipping decreases both counts by the same amount.
Cancellation releases the reserved units while preserving physical stock.

The [lifecycle contract](lifecycle.py.v.md) imports that stock contract and
proves the stock changes for each order event. Its state machine checks every
state and event pair, including repeated shipments and attempts to ship pending
orders. A Mermaid sequence exercises cancelling a hold and reusing the units.

The [SQLite adapter](database.py) supplies the proof preconditions from validated
quantities and database constraints. The CLI parses a quantity as an integer,
and the adapter checks its exact built-in type and stock bounds before invoking
the verified functions. SQLite constraints enforce the modeled bounds on the
records the adapter reads. It takes the write lock before reading
the order or stock and commits both changes together. Native tests cover a
forced failure between the stock and order updates, and two overlapping
reservations for the last unit using separate connections.

## An oversell that the examples miss

Change the reservation check to compare the request against `current.on_hand`.
The rows for that function still pass. Z3 finds an oversell, for example
`Stock(on_hand=21239, reserved=21239)` with a request for one unit. All units
are already spoken for, so accepting the request would break the invariant.
The [native regression test](test_warehouse.py) checks the relationship in the
witness so it also works with other solver-generated values.

```bash
uv run antivenin verify examples/warehouse --json
uv run pytest examples/warehouse -q
```
