import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event

import pytest

from antivenin.verification import check_module, run, run_examples

from . import database, stock
from .database import Warehouse, WarehouseError
from .lifecycle import OrderEvent, OrderState
from .stock import Stock


@pytest.fixture
def warehouse(tmp_path: Path) -> Warehouse:
    store = Warehouse(tmp_path / "warehouse.db")
    store.initialize()
    return store


def test_cancelling_orders_releases_only_their_reserved_units(warehouse: Warehouse):
    warehouse.receive("widget", 5)
    warehouse.place("a", "widget", 3)
    warehouse.place("b", "widget", 2)
    warehouse.place("c", "widget", 4)

    with pytest.raises(WarehouseError, match="Cannot ship"):
        warehouse.apply("a", OrderEvent.Ship)
    assert warehouse.apply("a", OrderEvent.Reserve).state is OrderState.Reserved
    assert warehouse.apply("c", OrderEvent.Cancel).state is OrderState.Cancelled
    assert warehouse.inventory("widget") == Stock(5, 3)
    assert warehouse.apply("b", OrderEvent.Reserve).state is OrderState.Reserved
    assert warehouse.apply("a", OrderEvent.Cancel).state is OrderState.Cancelled
    with pytest.raises(WarehouseError, match="Cannot cancel"):
        warehouse.apply("a", OrderEvent.Cancel)
    assert warehouse.inventory("widget") == Stock(5, 2)
    assert warehouse.apply("b", OrderEvent.Ship).state is OrderState.Shipped
    assert warehouse.inventory("widget") == Stock(3, 0)


def test_rejected_inputs_preserve_inventory_and_existing_orders(warehouse: Warehouse):
    limit = stock.stock_limit()
    warehouse.receive("widget", limit)
    warehouse.place("a", "widget", 1)

    with pytest.raises(WarehouseError, match="stock limit"):
        warehouse.receive("widget", 1)
    with pytest.raises(WarehouseError, match="Units must be an integer"):
        warehouse.receive("widget", 0)
    with pytest.raises(WarehouseError, match="Units must be an integer"):
        warehouse.place("invalid", "widget", limit + 1)
    with pytest.raises(WarehouseError, match="Unknown SKU"):
        warehouse.place("unknown", "missing", 1)
    with pytest.raises(WarehouseError, match="already exists"):
        warehouse.place("a", "widget", 2)

    assert warehouse.inventory("widget") == Stock(limit, 0)
    assert warehouse.order("a").units == 1


def test_failed_order_write_rolls_back_stock_and_can_be_retried(warehouse: Warehouse):
    warehouse.receive("widget", 5)
    warehouse.place("a", "widget", 2)
    warehouse.apply("a", OrderEvent.Reserve)
    with closing(sqlite3.connect(warehouse.path)) as connection, connection:
        connection.execute("""
            CREATE TRIGGER fail_ship BEFORE UPDATE OF state ON orders
            WHEN NEW.state = 'Shipped'
            BEGIN SELECT RAISE(ABORT, 'simulated order write failure'); END
            """)

    with pytest.raises(sqlite3.IntegrityError, match="simulated order write failure"):
        warehouse.apply("a", OrderEvent.Ship)
    assert warehouse.inventory("widget") == Stock(5, 2)
    assert warehouse.order("a").state is OrderState.Reserved

    with closing(sqlite3.connect(warehouse.path)) as connection, connection:
        connection.execute("DROP TRIGGER fail_ship")
    assert warehouse.apply("a", OrderEvent.Ship).state is OrderState.Shipped
    assert warehouse.inventory("widget") == Stock(3, 0)


def test_overlapping_reservations_serialize_before_reading_stock(
    warehouse: Warehouse, monkeypatch: pytest.MonkeyPatch
):
    warehouse.receive("widget", 1)
    warehouse.place("a", "widget", 1)
    warehouse.place("b", "widget", 1)

    first_has_read = Event()
    second_is_beginning = Event()
    original_connection = warehouse._connection
    original_policy = database.stock_after_event

    def trace(statement: str) -> None:
        if first_has_read.is_set() and statement == "BEGIN IMMEDIATE":
            second_is_beginning.set()

    @contextmanager
    def traced_connection():
        with original_connection() as connection:
            connection.set_trace_callback(trace)
            yield connection

    def controlled_policy(*args, **kwargs):
        if not first_has_read.is_set():
            first_has_read.set()
            assert second_is_beginning.wait(timeout=5)
        return original_policy(*args, **kwargs)

    monkeypatch.setattr(warehouse, "_connection", traced_connection)
    monkeypatch.setattr(database, "stock_after_event", controlled_policy)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(warehouse.apply, "a", OrderEvent.Reserve)
        assert first_has_read.wait(timeout=5)
        second = executor.submit(warehouse.apply, "b", OrderEvent.Reserve)
        assert first.result(timeout=5).state is OrderState.Reserved
        with pytest.raises(WarehouseError, match="Insufficient stock"):
            second.result(timeout=5)
    assert warehouse.order("b").state is OrderState.Pending
    assert warehouse.inventory("widget") == Stock(1, 1)


def test_cli_persists_stock_and_order_between_invocations(tmp_path: Path):
    path = tmp_path / "warehouse.db"
    command = [sys.executable, "-m", "examples.warehouse", "--db", str(path)]
    repo = Path(__file__).resolve().parents[2]

    def invoke(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*command, *args], cwd=repo, capture_output=True, text=True, timeout=5
        )

    for args in (
        ("init",),
        ("receive", "widget", "5"),
        ("place", "a", "widget", "2"),
        ("reserve", "a"),
        ("ship", "a"),
    ):
        invoke(*args).check_returncode()

    repeated = invoke("ship", "a")
    assert repeated.returncode == 1
    assert "Cannot ship order a in Shipped state" in repeated.stderr
    inventory = invoke("stock", "widget")
    inventory.check_returncode()
    assert inventory.stdout == "widget: on hand=3, reserved=0, available=3\n"
    order = invoke("order", "a")
    order.check_returncode()
    assert order.stdout == "a: Shipped, sku=widget, units=2\n"


def test_proof_refutes_reserving_against_physical_stock(tmp_path: Path):
    z3 = shutil.which("z3")
    if z3 is None:
        pytest.skip("Z3 is required for the proof example")
    original = Path(stock.__file__)
    spec = tmp_path / "stock.py.v.md"
    shutil.copyfile(original.with_suffix(".py.v.md"), spec)
    source = original.read_text(encoding="utf-8")
    broken = source.replace(
        "if units > current.on_hand - current.reserved:", "if units > current.on_hand:"
    )
    assert broken != source
    (tmp_path / "stock.py").write_text(broken, encoding="utf-8")

    checked, issues = check_module(spec)
    assert issues == []
    assert checked is not None
    examples, failure = run_examples(checked)
    assert examples > 0 and failure is None
    report = run([spec], proof=True, z3=z3)
    assert report["stage"] == "proof"
    [diagnostic] = report["diagnostics"]
    assert diagnostic["target"] == "reserve"
    assert "Stock invariant" in diagnostic["message"]
    inputs = diagnostic["witness"]["inputs"]
    current = inputs["current"]
    assert current["on_hand"] - current["reserved"] < inputs["units"] <= current["on_hand"]
