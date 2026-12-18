"""Deterministic Core scenarios over explicit Python capability ports."""

import ast
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from verifiedmark import Diagnostic, SpecScenario

from .document import FunctionSpec
from .errors import VerificationError
from .signature import ports_for, scalar_literal
from .source import call_arguments
from .value_types import Port, Value, accepts, report_value

CLOCK = re.compile(r"""clock\s*=\s*(['"])(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z)\1""")
ROW = re.compile(r"db\[(-?[0-9]+)\]\s*(.*)")
ADVANCE = re.compile(r"advance_clock\(([0-9]+)\s*(ms|s|m|h)\)")
SEED = re.compile(r"seed\s*=\s*([0-9]+)")
MILLISECONDS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Clock:
    ticks: int
    advance: bool = False


@dataclass(frozen=True)
class Row:
    key: int
    value: int | None
    setup: bool = False


@dataclass(frozen=True)
class Seed:
    value: int


@dataclass(frozen=True)
class Invoke:
    args: list[Value]
    kwargs: dict[str, Value]


@dataclass(frozen=True)
class Expect:
    value: Value


@dataclass(frozen=True)
class Scenario:
    function: str
    label: str
    line: int
    ports: dict[str, Port]
    steps: list[tuple[int, Clock | Row | Seed | Invoke | Expect]]

    @property
    def id(self) -> str:
        return f"{self.function}[{self.label}]"

    @property
    def seed(self) -> int:
        return next((step.value for _, step in self.steps if isinstance(step, Seed)), 0)


def value(text: str) -> Value:
    return expression_value(ast.parse(text, mode="eval").body)


def expression_value(node: ast.expr) -> Value:
    if isinstance(node, ast.Name) and node.id in {"true", "false"}:
        return node.id == "true"
    return scalar_literal(node)


def row_step(text: str, setup: bool) -> Row:
    if not (match := ROW.fullmatch(text)):
        raise ValueError("Expected an integer-keyed db row.")
    key, operation = match.groups()
    operator = "=" if setup else "=="
    if operation == "is absent":
        return Row(int(key), None, setup)
    if not operation.startswith(operator):
        raise ValueError(f"Expected a db {operator!r} clause or 'is absent'.")
    row_value = value(operation.removeprefix(operator).strip())
    if type(row_value) is not int:
        raise ValueError("Virtual database rows require int values.")
    return Row(int(key), row_value, setup)


def invoke(spec: FunctionSpec, text: str, ports: dict[str, Port]) -> Invoke:
    call = ast.parse(text, mode="eval").body
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Name)
        or call.func.id != spec.function.name
    ):
        raise ValueError("A scenario must call its enclosing function.")
    args, kwargs = call_arguments(call, expression_value)
    if kwargs.keys() & ports.keys():
        raise ValueError("Scenario capability ports are injected by the runner.")
    bound = spec.signature.bind(*args, **kwargs, **ports)
    bound.apply_defaults()
    for name, arg in bound.arguments.items():
        if name not in ports and not accepts(spec.signature.parameters[name].annotation, arg):
            raise ValueError(f"Invalid value for scenario parameter {name!r}.")
    return Invoke(args, kwargs)


def setup_step(text: str, caps: set[str]) -> Clock | Row | Seed:
    if "rng" in caps and (match := SEED.fullmatch(text)):
        return Seed(int(match[1]))
    if "clock" in caps and (match := CLOCK.fullmatch(text)):
        instant = datetime.fromisoformat(match[2].removesuffix("Z") + "+00:00")
        elapsed = instant - EPOCH
        return Clock((elapsed.days * 86400 + elapsed.seconds) * 1000 + elapsed.microseconds // 1000)
    if "db" in caps:
        return row_step(text, setup=True)
    raise ValueError("Unsupported setup clause for these capabilities.")


def parse_step(spec: FunctionSpec, kind: str, text: str, ports: dict[str, Port]):
    caps = {port.capability for port in ports.values()}
    if kind == "given":
        return setup_step(text, caps)
    if kind == "when":
        if "clock" in caps and (match := ADVANCE.fullmatch(text)):
            return Clock(int(match[1]) * MILLISECONDS[match[2]], advance=True)
        return invoke(spec, text, ports)
    if kind == "then":
        if text.startswith("returns =="):
            expected = value(text.removeprefix("returns ==").strip())
            if not accepts(spec.signature.return_annotation, expected):
                raise ValueError("Scenario assertion must match the return type.")
            return Expect(expected)
        if "db" in caps:
            return row_step(text, setup=False)
    raise ValueError(f"Unsupported {kind!r} scenario clause for these capabilities.")


def compile_scenario(spec: FunctionSpec, scenario: SpecScenario, lines: list[int]) -> Scenario:
    ports = ports_for(spec.signature)
    history = ScenarioOrder()
    compiled = []
    for entry, line in zip(scenario.steps, lines[1:], strict=True):
        try:
            step = parse_step(spec, entry.kind, entry.expression, ports)
            history.record(entry.kind, step)
        except (SyntaxError, ValueError, TypeError) as error:
            raise VerificationError(str(error), stage="parse", line=line) from error
        compiled.append((line, step))
    if not history.asserted:
        raise VerificationError(
            "Every scenario must exercise and assert a call.", stage="parse", line=lines[0]
        )
    return Scenario(spec.function.name, scenario.label, lines[0], ports, compiled)


@dataclass
class ScenarioOrder:
    started: bool = False
    called: bool = False
    asserted: bool = False
    seeded: bool = False

    def record(self, kind: str, step: Clock | Row | Seed | Invoke | Expect) -> None:
        if kind == "given" and self.started:
            raise ValueError("Scenario setup must precede all When and Then clauses.")
        if kind == "when":
            self.started = True
        if isinstance(step, Seed):
            if self.seeded:
                raise ValueError("Set the scenario seed once.")
            self.seeded = True
        if isinstance(step, Invoke):
            if self.called and not self.asserted:
                raise ValueError("Assert an invocation before starting another.")
            self.called, self.asserted = True, False
        if kind == "then":
            if not self.called:
                raise ValueError("Scenario assertions require a preceding call.")
            self.asserted = True


def scenarios_for(spec: FunctionSpec) -> list[Scenario]:
    return [
        compile_scenario(spec, scenario, lines)
        for scenario, lines in zip(spec.function.scenarios, spec.scenario_lines, strict=True)
    ]


@dataclass
class VirtualHost:
    clock_ms: int | None = None
    rows: dict[int, int] = field(default_factory=dict)
    rng: random.Random = field(default_factory=lambda: random.Random(0))
    calls: list[str] = field(default_factory=list)

    def clock(self) -> int:
        if self.clock_ms is None:
            raise VerificationError(
                "Initialize the virtual clock before using it.", stage="scenario"
            )
        self.calls.append("clock")
        return self.clock_ms

    def load(self, key: int) -> int | None:
        self.calls.append("load")
        return self.rows.get(key)

    def store(self, key: int, item: int) -> None:
        self.calls.append("store")
        self.rows[key] = item

    def rand_int(self, low: int, high: int) -> int:
        if low > high:
            raise VerificationError("Virtual RNG range must be ordered.", stage="scenario")
        self.calls.append("rand_int")
        return self.rng.randint(low, high)

    def apply_setup(self, step: Clock | Row) -> None:
        match step:
            case Clock(ticks=ticks, advance=False):
                self.clock_ms = ticks
            case Row(key=key, value=None, setup=True):
                self.rows.pop(key, None)
            case Row(key=key, value=item, setup=True):
                self.rows[key] = item
            case _:
                raise VerificationError("Expected a virtual host setup step.", stage="scenario")


def run_scenario(namespace: dict, scenario: Scenario, spec: str) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(scenario.seed))
    ports = {name: getattr(host, port.parameter) for name, port in scenario.ports.items()}
    actual = None
    for line, step in scenario.steps:
        expected = None
        observed = None
        try:
            match step:
                case Seed():
                    continue
                case Clock(ticks=ticks, advance=True):
                    host.clock_ms = host.clock() + ticks
                    continue
                case Clock() | Row(setup=True):
                    host.apply_setup(step)
                    continue
                case Invoke(args=args, kwargs=kwargs):
                    actual = namespace[scenario.function](*args, **kwargs, **ports)
                    continue
                case Expect(value=item):
                    expected, observed = item, actual
                case Row(key=key, value=item):
                    expected, observed = item, host.load(key)
        except VerificationError as error:
            return scenario_diagnostic(scenario, spec, line, str(error))
        if type(observed) is not type(expected) or observed != expected:
            return scenario_diagnostic(
                scenario, spec, line, "Scenario assertion failed.", expected, observed
            )
    return None


def scenario_diagnostic(
    scenario: Scenario,
    spec: str,
    line: int,
    message: str,
    expected: Value = None,
    actual: Value = None,
) -> Diagnostic:
    return Diagnostic(
        "scenario",
        message,
        spec=spec,
        target=scenario.function,
        line=line,
        witness={
            "kind": "scenario",
            "seed": scenario.seed,
            "inputs": {"scenario": scenario.label},
            "expected": report_value(expected),
            "actual": report_value(actual),
        },
    )
