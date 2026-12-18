"""Deterministic Core scenarios over explicit Python capability ports."""

import ast
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from verifiedmark import Diagnostic, SpecScenario

from .document import FunctionSpec
from .errors import VerificationError
from .examples import FixtureData, checked_cell
from .invocations import CALL, Invocation, invoke, parse_invocation
from .records import Records, from_python
from .signature import scalar_literal
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import Value, report_value
from .virtual_host import Clock, File, Response, Row, VirtualHost, virtual_path

CLOCK = re.compile(
    r"""clock\s*=\s*(['"])(\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.[0-9]+)?)(?:[Zz]|\+00:00)\1"""
)
STORAGE = re.compile(r"(db|fs)\[(" + STRING_TOKEN + r"|-?[0-9]+)\]\s*(.*)")
HTTP = re.compile(r"http ([A-Za-z0-9!#$%&'*+.^_`|~-]+) (" + STRING_TOKEN + r")\s+(.+)")
ADVANCE = re.compile(r"advance_clock\(([0-9]+)\s*(ms|s|m|h)\)")
ASSERTION = re.compile(r"(returns|stdout)\s+(==|contains)\s+(.+)")
SEED = re.compile(r"seed\s*=\s*(-?[0-9]+)")
MILLISECONDS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Seed:
    value: int


@dataclass(frozen=True)
class Expect:
    value: Value
    stdout: bool = False
    contains: bool = False


@dataclass(frozen=True)
class ExpectRequest:
    method: str
    url: str
    called: bool
    body: bytes | None = None


@dataclass(frozen=True)
class Scenario:
    function: str
    label: str
    line: int
    records: Records
    steps: list[
        tuple[int, Clock | Row | File | Response | Seed | Invocation | Expect | ExpectRequest]
    ]

    @property
    def id(self) -> str:
        return f"{self.function}[{self.label}]"

    @property
    def seed(self) -> int:
        return next((step.value for _, step in self.steps if isinstance(step, Seed)), 0)


def value(text: str) -> Value:
    if STRING.fullmatch(text):
        return decode_string(text, None)
    if text == "unit":
        return None
    return expression_value(ast.parse(text, mode="eval").body)


def expression_value(node: ast.expr) -> Value:
    if isinstance(node, ast.Name) and node.id in {"true", "false"}:
        return node.id == "true"
    if isinstance(node, ast.List):
        items = [scalar_literal(item) for item in node.elts]
        if all(type(item) is int for item in items):
            return items
    return scalar_literal(node)


def as_bytes(item: Value) -> bytes:
    if isinstance(item, str):
        return item.encode("utf-8")
    if isinstance(item, bytes):
        return item
    raise ValueError("Expected a text or byte literal.")


def storage_step(match: re.Match, setup: bool) -> Row | File:
    store, raw_key, operation = match.groups()
    key = value(raw_key)
    operator = "=" if setup else "=="
    if operation == "is absent":
        item = None
    elif operation.startswith(operator):
        item = value(operation.removeprefix(operator).strip())
    else:
        raise ValueError(f"Expected a storage {operator!r} clause or 'is absent'.")
    if store == "fs" and isinstance(key, str):
        return File(virtual_path(key), None if item is None else as_bytes(item), setup)
    if store == "db":
        if type(key) is int and (item is None or type(item) is int):
            return Row(key, item, setup)
        if isinstance(key, str):
            return Row(key, None if item is None else as_bytes(item), setup)
    raise ValueError("Use a text path, text-keyed byte row, or integer-keyed integer row.")


def http_step(match: re.Match, setup: bool) -> Response | ExpectRequest:
    method, raw_url, operation = match.groups()
    url = value(raw_url)
    if not isinstance(url, str):
        raise ValueError("An HTTP fixture URL must be text.")
    if not setup:
        if operation == "was called":
            return ExpectRequest(method, url, True)
        if operation == "was not called":
            return ExpectRequest(method, url, False)
        if operation.startswith("was called with "):
            return ExpectRequest(method, url, True, as_bytes(value(operation[16:])))
        raise ValueError("Expected an HTTP request assertion.")
    if operation == "-> timeout":
        return Response(method, url, None, None)
    response = re.fullmatch(r"->\s+([1-5][0-9]{2})\s+(.+)", operation)
    if response is None:
        raise ValueError("Expected an HTTP status and body or timeout.")
    return Response(method, url, int(response[1]), as_bytes(value(response[2])))


def setup_step(text: str) -> Clock | Row | File | Response | Seed:
    if match := SEED.fullmatch(text):
        return Seed(int(match[1]))
    if match := CLOCK.fullmatch(text):
        whole, _, fraction = match[2].partition(".")
        instant = datetime.fromisoformat(whole + "+00:00")
        elapsed = instant - EPOCH
        return Clock(
            (elapsed.days * 86400 + elapsed.seconds) * 1000 + int(fraction[:3].ljust(3, "0"))
        )
    if match := STORAGE.fullmatch(text):
        return storage_step(match, setup=True)
    if match := HTTP.fullmatch(text):
        return http_step(match, setup=True)
    raise ValueError("Unsupported setup clause for these capabilities.")


def expect_step(
    spec: FunctionSpec, text: str, data: FixtureData, line: int
) -> Expect | Row | File | ExpectRequest:
    if match := ASSERTION.fullmatch(text):
        target, operator, raw = match.groups()
        stdout = target == "stdout"
        contains = operator == "contains"
        kind = bytes if stdout or contains else spec.signature.return_annotation
        return Expect(checked_cell(data, raw, kind, spec.overflow, line), stdout, contains)
    if match := STORAGE.fullmatch(text):
        return storage_step(match, setup=False)
    if match := HTTP.fullmatch(text):
        return http_step(match, setup=False)
    raise ValueError("Unsupported scenario assertion.")


def validate_assertion(text: str) -> None:
    if ASSERTION.fullmatch(text):
        return
    if match := STORAGE.fullmatch(text):
        storage_step(match, setup=False)
    elif match := HTTP.fullmatch(text):
        http_step(match, setup=False)
    else:
        raise ValueError("Unsupported scenario assertion.")


def compile_scenario(
    spec: FunctionSpec,
    scenario: SpecScenario,
    lines: list[int],
    exports: dict[str, FunctionSpec],
    data: FixtureData,
) -> Scenario:
    history = ScenarioOrder()
    current = spec
    compiled = []
    for entry, line in zip(scenario.steps, lines[1:], strict=True):
        try:
            text = entry.expression
            if entry.kind == "given":
                step = setup_step(text)
            elif entry.kind == "then":
                step = expect_step(current, text, data, line)
            elif match := ADVANCE.fullmatch(text):
                step = Clock(int(match[1]) * MILLISECONDS[match[2]], advance=True)
            elif (call := CALL.fullmatch(text)) and call[1] in exports:
                current = exports[call[1]]
                step = parse_invocation(current, call[2], data, line)
            else:
                raise ValueError("A scenario When must call an exported function or advance_clock.")
            history.record(entry.kind, step)
        except (SyntaxError, ValueError, TypeError) as error:
            raise VerificationError(str(error), stage="parse", line=line) from error
        compiled.append((line, step))
    if not history.asserted:
        raise VerificationError(
            "Every scenario must exercise and assert a call.", stage="parse", line=lines[0]
        )
    return Scenario(spec.function.name, scenario.label, lines[0], data.records, compiled)


@dataclass
class ScenarioOrder:
    started: bool = False
    called: bool = False
    asserted: bool = False
    seeded: bool = False

    def record(self, kind: str, step: Clock | Row | Seed | Invocation | Expect) -> None:
        if kind == "given" and self.started:
            raise ValueError("Scenario setup must precede all When and Then clauses.")
        if kind == "when":
            self.started = True
        if isinstance(step, Seed):
            if self.seeded:
                raise ValueError("Set the scenario seed once.")
            self.seeded = True
        if isinstance(step, Invocation):
            self.called, self.asserted = True, False
        if kind == "then":
            if not self.called:
                raise ValueError("Scenario assertions require a preceding call.")
            self.asserted = True


def scenarios_for(
    spec: FunctionSpec, specs: list[FunctionSpec], data: FixtureData
) -> list[Scenario]:
    exports = {item.function.name: item for item in specs}
    return [
        compile_scenario(spec, scenario, lines, exports, data)
        for scenario, lines in zip(spec.function.scenarios, spec.scenario_lines, strict=True)
    ]


def run_scenario(namespace: dict, scenario: Scenario, spec: str) -> Diagnostic | None:
    starting_clock = next(
        (step.value for _, step in scenario.steps if isinstance(step, Seed)), None
    )
    host = VirtualHost(rng=random.Random(scenario.seed), clock_ms=starting_clock)
    actual = None
    for line, step in scenario.steps:
        try:
            match step:
                case Seed():
                    continue
                case Clock(ticks=ticks, advance=True):
                    host.clock_ms = host.clock() + ticks
                    continue
                case Clock() | Row(setup=True) | File(setup=True) | Response():
                    host.apply_setup(step)
                    continue
                case Invocation():
                    host.stdout = b""
                    actual = from_python(invoke(step, namespace, host), scenario.records, namespace)
                    continue
                case _:
                    expected, observed = observe(step, host, actual)
        except (ArithmeticError, ValueError, TypeError) as error:
            return scenario_diagnostic(scenario, spec, line, str(error))
        if type(observed) is not type(expected) or observed != expected:
            return scenario_diagnostic(
                scenario, spec, line, "Scenario assertion failed.", expected, observed
            )
    return None


def observe(step: Expect | Row | File | ExpectRequest, host: VirtualHost, actual: Value):
    match step:
        case Expect(value=item, stdout=stdout, contains=contains):
            observed = host.stdout if stdout else actual
            return (True, item in as_bytes(observed)) if contains else (item, observed)
        case Row(key=key, value=item):
            return item, host.rows.get(key)
        case File(path=path, value=item):
            return item, host.files.get(path)
        case ExpectRequest(method=method, url=url, called=called, body=body):
            observed = any(
                request.method == method
                and request.url == url
                and (body is None or body == request.body)
                for request in host.requests
            )
            return called, observed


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
            "seed": abs(scenario.seed),
            "inputs": {
                "scenario": scenario.label,
                **({"scenario_seed": scenario.seed} if scenario.seed < 0 else {}),
            },
            "expected": report_value(expected),
            "actual": report_value(actual),
        },
    )
