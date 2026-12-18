"""Persist stock and order changes in the same SQLite transaction."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from . import stock
from .lifecycle import OrderEvent, OrderState, Rejected, step_order, stock_after_event
from .stock import Stock


class WarehouseError(Exception):
    """An invalid warehouse operation that leaves the database unchanged."""


@dataclass(frozen=True)
class Order:
    order_id: str
    sku: str
    units: int
    state: OrderState


class Warehouse:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    def initialize(self) -> None:
        limit = stock.stock_limit()
        states = ", ".join(f"'{state.name}'" for state in OrderState)
        with self._write() as connection:
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS inventory (
                    sku TEXT PRIMARY KEY NOT NULL CHECK (length(sku) > 0),
                    on_hand INTEGER NOT NULL,
                    reserved INTEGER NOT NULL,
                    CHECK (typeof(on_hand) = 'integer' AND typeof(reserved) = 'integer'),
                    CHECK (reserved BETWEEN 0 AND on_hand AND on_hand <= {limit})
                )
                """)
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY NOT NULL CHECK (length(order_id) > 0),
                    sku TEXT NOT NULL REFERENCES inventory(sku),
                    units INTEGER NOT NULL CHECK (
                        typeof(units) = 'integer' AND units BETWEEN 1 AND {limit}
                    ),
                    state TEXT NOT NULL CHECK (state IN ({states}))
                )
                """)

    def receive(self, sku: str, units: int) -> Stock:
        if not sku.strip():
            raise WarehouseError("SKU must be nonempty.")
        _validate_units(units)
        with self._write() as connection:
            current = _read_stock(connection, sku) or Stock(0, 0)
            updated = stock.receive(current, units)
            if updated is None:
                raise WarehouseError(f"Receipt would exceed the stock limit for {sku}.")
            _save_stock(connection, sku, updated)
            return updated

    def place(self, order_id: str, sku: str, units: int) -> Order:
        if not order_id.strip():
            raise WarehouseError("Order ID must be nonempty.")
        _validate_units(units)
        order = Order(order_id, sku, units, OrderState.Pending)
        with self._write() as connection:
            _require_stock(connection, sku)
            inserted = connection.execute(
                """INSERT INTO orders (order_id, sku, units, state) VALUES (?, ?, ?, ?)
                   ON CONFLICT (order_id) DO NOTHING""",
                (order_id, sku, units, order.state.name),
            )
            if inserted.rowcount == 0:
                raise WarehouseError(f"Order {order_id} already exists.")
        return order

    def apply(self, order_id: str, event: OrderEvent) -> Order:
        with self._write() as connection:
            order = _read_order(connection, order_id)
            decision = step_order(state=order.state, event=event)
            if isinstance(decision, Rejected):
                raise WarehouseError(
                    f"Cannot {event.name.lower()} order {order_id} in {order.state.name} state."
                )
            current = _require_stock(connection, order.sku)
            updated = stock_after_event(current, order.units, state=order.state, event=event)
            if updated is None:
                raise WarehouseError(
                    f"Insufficient stock to {event.name.lower()} order {order_id}."
                )
            if updated != current:
                _save_stock(connection, order.sku, updated)
            connection.execute(
                "UPDATE orders SET state = ? WHERE order_id = ?", (decision.state.name, order_id)
            )
            return replace(order, state=decision.state)

    def inventory(self, sku: str) -> Stock:
        with self._connection() as connection:
            return _require_stock(connection, sku)

    def order(self, order_id: str) -> Order:
        with self._connection() as connection:
            return _read_order(connection, order_id)


def _validate_units(units: int) -> None:
    limit = stock.stock_limit()
    if type(units) is not int or not 1 <= units <= limit:
        raise WarehouseError(f"Units must be an integer from 1 to {limit}.")


def _read_stock(connection: sqlite3.Connection, sku: str) -> Stock | None:
    row = connection.execute(
        "SELECT on_hand, reserved FROM inventory WHERE sku = ?", (sku,)
    ).fetchone()
    return None if row is None else Stock(*row)


def _require_stock(connection: sqlite3.Connection, sku: str) -> Stock:
    current = _read_stock(connection, sku)
    if current is None:
        raise WarehouseError(f"Unknown SKU {sku}.")
    return current


def _save_stock(connection: sqlite3.Connection, sku: str, current: Stock) -> None:
    connection.execute(
        """INSERT INTO inventory (sku, on_hand, reserved) VALUES (?, ?, ?)
           ON CONFLICT (sku) DO UPDATE SET on_hand = excluded.on_hand, reserved = excluded.reserved""",
        (sku, current.on_hand, current.reserved),
    )


def _read_order(connection: sqlite3.Connection, order_id: str) -> Order:
    row = connection.execute(
        "SELECT sku, units, state FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    if row is None:
        raise WarehouseError(f"Unknown order {order_id}.")
    sku, units, state = row
    return Order(order_id, sku, units, OrderState[state])
