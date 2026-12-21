"""Deterministic Core scenario parsing and compilation over Python capability ports."""

import ast
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from verifiedmark import SpecScenario

from .document import FunctionSpec
from .errors import VerificationError
from .examples import FixtureData, checked_cell
from .invocations import CALL, Invocation, parse_invocation
from .records import Records
from .scenario_runner import (
    MODELED_FAULTS as MODELED_FAULTS,
)
from .scenario_runner import (
    run_scenario as run_scenario,
)
from .scenario_runner import (
    scenario_diagnostic as scenario_diagnostic,
)
from .signature import scalar_literal
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import Value
from .virtual_host import Clock, File, Response, Row, Stdin, virtual_path

CLOCK = re.compile(
    r"""clock\s*=\s*(['"])(\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.[0-9]+)?)(?:[Zz]|\+00:00)\1"""
)
STORAGE = re.compile(r"(db|fs)\[(" + STRING_TOKEN + r"|-?[0-9]+)\]\s*(.*)")
HTTP = re.compile(r"http ([A-Za-z0-9!#$%&'*+.^_`|~-]+) (" + STRING_TOKEN + r")\s+(.+)")
HTTP_COUNT = re.compile(r"was called ([0-9]+) times( in last call)?")
FAILS_WITH = re.compile(r"fails\s+with\s+(" + STRING_TOKEN + r")")
ADVANCE = re.compile(r"advance_clock\(([0-9]+)\s*(ms|s|m|h)\)")
ASSERTION = re.compile(r"(returns|stdout|stderr)\s+(==|contains)\s+(.+)")
RETURN_SHORTHAND = re.compile(r"returns\s+(?!==|contains\b)(.+)")
SEED = re.compile(r"seed\s*=\s*(-?[0-9]+)")
STDIN = re.compile(r"stdin\s*=\s*(.+)")
FS_DIR = re.compile(r"fs\s+dir\s+" + STRING_TOKEN + r"\s+(?:exists|is\s+absent)")
PROC_STUB = re.compile(r"proc\s+" + STRING_TOKEN + r"(?:\s+\[.*\])?\s+->\s+.+")
PROC_CALL = re.compile(r"proc\s+" + STRING_TOKEN + r"(?:\s+\[.*\])?\s+was\s+(.+)")
HTTP_INBOUND_REQ = re.compile(
    r"http\s+request\s+[A-Z]+\s+" + STRING_TOKEN + r"(?:\s+headers\s+\{.*\})?(?:\s+body\s+.+)?"
)
HTTP_RESP_STATUS = re.compile(r"http\s+response\s+status\s*==\s*([0-9]{3})")
HTTP_RESP_OTHER = re.compile(
    r"http\s+response\s+(?:header\s+" + STRING_TOKEN + r"|body)\s+(?:==|contains)\s+.+"
)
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
    stderr: bool = False


@dataclass(frozen=True)
class ExpectRequest:
    method: str
    url: str
    called: bool
    body: bytes | None = None
    count: int | None = None
    last_call_only: bool = False


@dataclass(frozen=True)
class ExpectFailure:
    fault: str


ScenarioStep = (
    Clock
    | Row
    | File
    | Response
    | Seed
    | Stdin
    | Invocation
    | Expect
    | ExpectRequest
    | ExpectFailure
)


@dataclass(frozen=True)
class Scenario:
    function: str
    label: str
    line: int
    records: Records
    steps: list[tuple[int, ScenarioStep]]
    specs: dict[str, FunctionSpec] = field(default_factory=dict)
    constants: dict[str, Value] = field(default_factory=dict)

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
        return _http_assertion(method, url, operation)
    if operation == "-> timeout":
        return Response(method, url, None, None)
    response = re.fullmatch(r"->\s+([1-5][0-9]{2})\s+(.+)", operation)
    if response is None:
        raise ValueError("Expected an HTTP status and body or timeout.")
    return Response(method, url, int(response[1]), as_bytes(value(response[2])))


def _http_assertion(method: str, url: str, operation: str) -> ExpectRequest:
    if operation == "was called":
        return ExpectRequest(method, url, True)
    if operation == "was not called":
        return ExpectRequest(method, url, False)
    if operation.startswith("was called with "):
        return ExpectRequest(method, url, True, as_bytes(value(operation[16:])))
    if count_match := HTTP_COUNT.fullmatch(operation):
        return ExpectRequest(
            method, url, True, count=int(count_match[1]), last_call_only=bool(count_match[2])
        )
    raise ValueError("Expected an HTTP request assertion.")


def parse_fails_with(text: str) -> ExpectFailure:
    match = FAILS_WITH.fullmatch(text)
    if match is None:
        raise ValueError("Malformed scenario failure assertion; expected 'fails with \"<fault>\"'.")
    fault = decode_string(match[1], None)
    if not isinstance(fault, str) or not fault:
        raise ValueError("Scenario 'fails with' fault name must be a non-empty string.")
    return ExpectFailure(fault)


def setup_step(text: str) -> Clock | Row | File | Response | Seed | Stdin:
    if match := SEED.fullmatch(text):
        return Seed(int(match[1]))
    if match := STDIN.fullmatch(text):
        return Stdin(as_bytes(value(match[1].strip())))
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
) -> Expect | Row | File | ExpectRequest | ExpectFailure:
    if text.startswith("fails"):
        return parse_fails_with(text)
    if match := ASSERTION.fullmatch(text):
        target, operator, raw = match.groups()
        stdout = target == "stdout"
        stderr = target == "stderr"
        contains = operator == "contains"
        kind = bytes if stdout or stderr or contains else spec.signature.return_annotation
        return Expect(checked_cell(data, raw, kind, spec.overflow, line), stdout, contains, stderr)
    if match := RETURN_SHORTHAND.fullmatch(text):
        return Expect(
            checked_cell(
                data, match[1].strip(), spec.signature.return_annotation, spec.overflow, line
            ),
            False,
            False,
        )
    if match := STORAGE.fullmatch(text):
        return storage_step(match, setup=False)
    if match := HTTP.fullmatch(text):
        return http_step(match, setup=False)
    raise ValueError("Unsupported scenario assertion.")


def validate_setup_clause(text: str) -> None:
    if FS_DIR.fullmatch(text) or PROC_STUB.fullmatch(text) or HTTP_INBOUND_REQ.fullmatch(text):
        return
    setup_step(text)


def _validate_proc_assertion(text: str) -> None:
    match = PROC_CALL.fullmatch(text)
    if match is None:
        raise ValueError("Malformed proc scenario assertion.")
    op = match[1].strip()
    if op in {"called", "not called"} or op.startswith("called with "):
        return
    if not re.fullmatch(r"called\s+[0-9]+\s+times(?:\s+in\s+last\s+call)?", op):
        raise ValueError("Malformed proc call-count assertion.")


def _validate_core04_assertion(text: str) -> bool:
    if FS_DIR.fullmatch(text):
        return True
    if text.startswith("proc "):
        _validate_proc_assertion(text)
        return True
    if text.startswith("http response status"):
        match = HTTP_RESP_STATUS.fullmatch(text)
        if match is None or not 100 <= int(match[1]) <= 599:
            raise ValueError("Invalid HTTP response status assertion.")
        return True
    return HTTP_RESP_OTHER.fullmatch(text) is not None


def validate_assertion(text: str) -> None:
    if text.startswith("fails"):
        parse_fails_with(text)
        return
    if _validate_core04_assertion(text) or ASSERTION.fullmatch(text):
        return
    if match := RETURN_SHORTHAND.fullmatch(text):
        try:
            value(match[1].strip())
        except (SyntaxError, ValueError, TypeError) as error:
            raise ValueError("Unsupported scenario assertion.") from error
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
    compiled: list[tuple[int, ScenarioStep]] = []
    for entry, line in zip(scenario.steps, lines[1:], strict=True):
        try:
            text = entry.expression
            if entry.kind == "given":
                step: ScenarioStep = setup_step(text)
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
    return Scenario(
        spec.function.name,
        scenario.label,
        lines[0],
        data.records,
        compiled,
        specs=exports,
        constants=data.constants,
    )


@dataclass
class ScenarioOrder:
    started: bool = False
    called: bool = False
    asserted: bool = False
    seeded: bool = False

    def record(self, kind: str, step: ScenarioStep) -> None:
        if kind == "given" and self.started and not isinstance(step, Response):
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
