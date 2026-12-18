"""Deterministic Core scenarios over explicit Python capability ports."""

import ast
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from verifiedmark import Diagnostic, SpecScenario

from .arithmetic import accepts_value
from .document import FunctionSpec
from .errors import VerificationError
from .signature import ports_for, scalar_literal
from .source import call_arguments
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import OPTIONALS, Port, Value, report_value
from .virtual_host import Clock, File, Response, Row, VirtualHost, virtual_path

CLOCK = re.compile(r"""clock\s*=\s*(['"])(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z)\1""")
STORAGE = re.compile(r"(db|fs)\[(" + STRING_TOKEN + r"|-?[0-9]+)\]\s*(.*)")
HTTP = re.compile(r"http ([A-Z]+) (" + STRING_TOKEN + r")\s+(.+)")
ADVANCE = re.compile(r"advance_clock\(([0-9]+)\s*(ms|s|m|h)\)")
SEED = re.compile(r"seed\s*=\s*([0-9]+)")
MILLISECONDS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Seed:
    value: int


@dataclass(frozen=True)
class Invoke:
    function: str
    args: list[Value]
    kwargs: dict[str, Value]
    ports: dict[str, Port]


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
    steps: list[tuple[int, Clock | Row | File | Response | Seed | Invoke | Expect | ExpectRequest]]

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


def typed_scalar(spec: FunctionSpec, kind, item: Value) -> Value:
    scalar = OPTIONALS.get(kind, kind)
    if scalar is bytes and item is not None:
        item = as_bytes(item)
    if not accepts_value(kind, spec.overflow, item):
        raise ValueError("Scenario value does not match its declared type or arithmetic domain.")
    return item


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
    converted = {
        name: typed_scalar(spec, spec.signature.parameters[name].annotation, arg)
        for name, arg in bound.arguments.items()
        if name not in ports
    }
    arg_names = list(bound.arguments)[: len(args)]
    return Invoke(
        spec.function.name,
        [converted[name] for name in arg_names],
        {name: converted[name] for name in kwargs},
        ports,
    )


def setup_step(text: str) -> Clock | Row | File | Response | Seed:
    if match := SEED.fullmatch(text):
        return Seed(int(match[1]))
    if match := CLOCK.fullmatch(text):
        instant = datetime.fromisoformat(match[2].removesuffix("Z") + "+00:00")
        elapsed = instant - EPOCH
        return Clock((elapsed.days * 86400 + elapsed.seconds) * 1000 + elapsed.microseconds // 1000)
    if match := STORAGE.fullmatch(text):
        return storage_step(match, setup=True)
    if match := HTTP.fullmatch(text):
        return http_step(match, setup=True)
    raise ValueError("Unsupported setup clause for these capabilities.")


def parse_step(spec: FunctionSpec, kind: str, text: str, ports: dict[str, Port]):
    if kind == "given":
        return setup_step(text)
    if kind == "when":
        if match := ADVANCE.fullmatch(text):
            return Clock(int(match[1]) * MILLISECONDS[match[2]], advance=True)
        return invoke(spec, text, ports)
    if kind == "then":
        return expect_step(spec, text)
    raise ValueError(f"Unsupported {kind!r} scenario clause for these capabilities.")


def expect_step(spec: FunctionSpec, text: str) -> Expect | Row | File | ExpectRequest:
    if match := re.fullmatch(r"(returns|stdout)\s+(==|contains)\s+(.+)", text):
        target, operator, raw = match.groups()
        stdout = target == "stdout"
        contains = operator == "contains"
        item = value(raw)
        if stdout or contains:
            item = as_bytes(item)
        else:
            item = typed_scalar(spec, spec.signature.return_annotation, item)
        return Expect(item, stdout, contains)
    if match := STORAGE.fullmatch(text):
        return storage_step(match, setup=False)
    if match := HTTP.fullmatch(text):
        return http_step(match, setup=False)
    raise ValueError("Unsupported scenario assertion.")


def compile_scenario(
    spec: FunctionSpec, scenario: SpecScenario, lines: list[int], exports: dict[str, FunctionSpec]
) -> Scenario:
    history = ScenarioOrder()
    current = spec
    compiled = []
    for entry, line in zip(scenario.steps, lines[1:], strict=True):
        try:
            if entry.kind == "when":
                target = entry.expression.partition("(")[0].strip()
                if target != "advance_clock":
                    if target not in exports:
                        raise ValueError(f"Scenario calls unknown exported function {target!r}.")
                    current = exports[target]
            step = parse_step(current, entry.kind, entry.expression, ports_for(current.signature))
            history.record(entry.kind, step)
        except (SyntaxError, ValueError, TypeError) as error:
            raise VerificationError(str(error), stage="parse", line=line) from error
        compiled.append((line, step))
    if not history.asserted:
        raise VerificationError(
            "Every scenario must exercise and assert a call.", stage="parse", line=lines[0]
        )
    return Scenario(spec.function.name, scenario.label, lines[0], compiled)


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
            self.called, self.asserted = True, False
        if kind == "then":
            if not self.called:
                raise ValueError("Scenario assertions require a preceding call.")
            self.asserted = True


def scenarios_for(spec: FunctionSpec, specs: list[FunctionSpec]) -> list[Scenario]:
    exports = {item.function.name: item for item in specs}
    return [
        compile_scenario(spec, scenario, lines, exports)
        for scenario, lines in zip(spec.function.scenarios, spec.scenario_lines, strict=True)
    ]


def run_scenario(namespace: dict, scenario: Scenario, spec: str) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(scenario.seed))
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
                case Invoke(function=function, args=args, kwargs=kwargs, ports=ports):
                    host.stdout = b""
                    actual = namespace[function](
                        *args,
                        **kwargs,
                        **{name: getattr(host, port.parameter) for name, port in ports.items()},
                    )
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
            "seed": scenario.seed,
            "inputs": {"scenario": scenario.label},
            "expected": report_value(expected),
            "actual": report_value(actual),
        },
    )
