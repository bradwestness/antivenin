"""Run the warehouse example with Python's standard library."""

import argparse
import sqlite3
import sys
from pathlib import Path

from .database import Order, Warehouse, WarehouseError
from .lifecycle import OrderEvent
from .stock import Stock, available


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Receive stock and fulfill single-SKU orders.")
    parser.add_argument("--db", type=Path, required=True, help="path to the SQLite database")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the warehouse tables")

    receive = commands.add_parser("receive", help="add physical stock")
    receive.add_argument("sku")
    receive.add_argument("units", type=int)
    commands.add_parser("stock", help="show stock for a SKU").add_argument("sku")

    place = commands.add_parser("place", help="create a pending order")
    place.add_argument("order_id")
    place.add_argument("sku")
    place.add_argument("units", type=int)
    commands.add_parser("order", help="show an order").add_argument("order_id")
    for command, help_text in (
        ("reserve", "hold stock for a pending order"),
        ("ship", "ship a reserved order"),
        ("cancel", "cancel a pending or reserved order"),
    ):
        commands.add_parser(command, help=help_text).add_argument("order_id")
    return parser


def _run(warehouse: Warehouse, args: argparse.Namespace) -> Stock | Order | None:
    match args.command:
        case "init":
            warehouse.initialize()
            return None
        case "receive":
            return warehouse.receive(args.sku, args.units)
        case "stock":
            return warehouse.inventory(args.sku)
        case "place":
            return warehouse.place(args.order_id, args.sku, args.units)
        case "order":
            return warehouse.order(args.order_id)
        case "reserve" | "ship" | "cancel":
            return warehouse.apply(args.order_id, OrderEvent[args.command.title()])
        case _:
            raise ValueError(f"Unknown command {args.command}.")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = _run(Warehouse(args.db), args)
    except (WarehouseError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    if isinstance(result, Stock):
        print(
            f"{args.sku}: on hand={result.on_hand}, reserved={result.reserved}, available={available(result)}"
        )
    if isinstance(result, Order):
        print(f"{result.order_id}: {result.state.name}, sku={result.sku}, units={result.units}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
