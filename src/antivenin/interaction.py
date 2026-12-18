"""Execute Core Mermaid sequence calls against a checked Python snapshot."""

import random
import re
from dataclasses import dataclass
from inspect import Parameter

from verifiedmark import Diagnostic

from .document import FunctionSpec, SequenceSource
from .errors import VerificationError
from .examples import FixtureData, checked_cell
from .record_fixtures import comma_parts
from .records import Records, as_python, from_python
from .signature import ports_for
from .value_types import Port, Value, report_value
from .virtual_host import VirtualHost

PARTICIPANT = re.compile(r"(?:participant|actor)\s+[A-Za-z_][A-Za-z_0-9]*(?:\s+as\s+.+)?")
ARROW = re.compile(r"([\w-]+?)\s*(-->>|->>)\s*([\w-]+)\s*:\s*(.+)")
CALL = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\((.*)\)")
KEYWORD = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*)")
NOTE = re.compile(r"Note\s+(?:over|left of|right of)\s+[^:]+:\s*stdout\s+(.+)")


@dataclass(frozen=True)
class Call:
    function: str
    origin: str
    receiver: str
    args: list[Value]
    kwargs: dict[str, Value]
    ports: dict[str, Port]


@dataclass(frozen=True)
class Return:
    value: Value
    wildcard: bool


@dataclass(frozen=True)
class Stdout:
    value: bytes


@dataclass(frozen=True)
class Sequence:
    label: str
    line: int
    seed: int
    records: Records
    steps: list[Call | Return | Stdout]


def call_parts(text: str) -> tuple[list[str], dict[str, str]]:
    args, kwargs = [], {}
    for part in comma_parts(text):
        if keyword := KEYWORD.fullmatch(part):
            name, value = keyword.groups()
            if name in kwargs or not value:
                raise ValueError(f"Repeated or empty sequence keyword {name!r}.")
            kwargs[name] = value
        elif kwargs:
            raise ValueError("Sequence positional arguments precede keyword arguments.")
        else:
            args.append(part)
    return args, kwargs


def parse_call(
    spec: FunctionSpec, args_text: str, paths: tuple[str, str], data: FixtureData, line: int
) -> Call:
    args, kwargs = call_parts(args_text)
    ports = ports_for(spec.signature)
    if kwargs.keys() & ports.keys():
        raise ValueError("Sequence capability ports are supplied by the runner.")
    bound = spec.signature.bind(*args, **kwargs, **ports)
    values = {
        name: checked_cell(
            data, raw, spec.signature.parameters[name].annotation, spec.overflow, line
        )
        for name, raw in bound.arguments.items()
        if name not in ports
    }
    positional = [
        values[name]
        for name in list(bound.arguments)[: len(args)]
        if spec.signature.parameters[name].kind
        in {Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD}
    ]
    return Call(
        spec.function.name, *paths, positional, {name: values[name] for name in kwargs}, ports
    )


def parse_return(text: str, spec: FunctionSpec, data: FixtureData, line: int) -> Return:
    if text in {"_", "any"}:
        return Return(None, True)
    return Return(
        checked_cell(data, text, spec.signature.return_annotation, spec.overflow, line), False
    )


def compile_sequence(
    source: SequenceSource, specs: list[FunctionSpec], data: FixtureData
) -> Sequence:
    exports = {spec.function.name: spec for spec in specs}
    lines = [
        text.strip()
        for text in source.diagram
        if text.strip() and not text.strip().startswith("%%")
    ]
    if not lines or lines[0] != "sequenceDiagram":
        raise VerificationError(
            "Expected a Mermaid sequenceDiagram.", stage="parse", line=source.line
        )
    try:
        steps = sequence_steps(lines[1:], exports, data, source.line)
    except (ValueError, TypeError) as error:
        raise VerificationError(
            f"Sequence {source.label!r}: {error}", stage="parse", line=source.line
        ) from error
    return Sequence(source.label, source.line, source.seed or 0, data.records, steps)


def sequence_steps(lines, exports, data, line) -> list[Call | Return | Stdout]:
    steps = []
    pending = None
    for text in lines:
        if PARTICIPANT.fullmatch(text):
            continue
        if note := NOTE.fullmatch(text):
            if not steps:
                raise ValueError("A stdout assertion needs a preceding call.")
            steps.append(Stdout(data.cell(note[1], bytes, line)))
            continue
        arrow = ARROW.fullmatch(text)
        if arrow is None:
            raise ValueError(f"Unsupported Mermaid step {text!r}.")
        origin, operator, receiver, payload = arrow.groups()
        if operator == "->>":
            call = CALL.fullmatch(payload)
            if pending is not None or call is None or call[1] not in exports:
                raise ValueError(
                    "Expected a call to a local exported function after the previous return."
                )
            pending = parse_call(exports[call[1]], call[2], (origin, receiver), data, line)
            steps.append(pending)
        else:
            if pending is None or (pending.receiver, pending.origin) != (origin, receiver):
                raise ValueError("Sequence return does not match its call.")
            steps.append(parse_return(payload, exports[pending.function], data, line))
            pending = None
    if pending is not None or not steps:
        raise ValueError("A sequence needs complete call and return pairs.")
    return steps


def invoke_call(call: Call, namespace: dict, host: VirtualHost):
    ports = {name: getattr(host, port.parameter) for name, port in call.ports.items()}
    return namespace[call.function](
        *(as_python(arg, namespace) for arg in call.args),
        **{name: as_python(arg, namespace) for name, arg in call.kwargs.items()},
        **ports,
    )


def run_sequence(sequence: Sequence, namespace: dict, spec: str) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(sequence.seed), clock_ms=sequence.seed)
    actual = None
    for step in sequence.steps:
        if isinstance(step, Call):
            try:
                host.stdout = b""
                actual = from_python(
                    invoke_call(step, namespace, host), sequence.records, namespace
                )
            except (ArithmeticError, TypeError, ValueError) as error:
                return failure(sequence, spec, f"Sequence call raised {type(error).__name__}.")
        elif isinstance(step, Return):
            if not step.wildcard and (type(actual) is not type(step.value) or actual != step.value):
                return failure(
                    sequence, spec, "Sequence returned a different value.", step.value, actual
                )
        elif step.value != host.stdout:
            return failure(sequence, spec, "Sequence stdout differs.", step.value, host.stdout)
    return None


def failure(sequence: Sequence, spec: str, message: str, expected=None, actual=None) -> Diagnostic:
    return Diagnostic(
        "scenario",
        message,
        spec=spec,
        target=sequence.label,
        line=sequence.line,
        witness={
            "kind": "scenario",
            "seed": sequence.seed,
            "expected": report_value(expected),
            "actual": report_value(actual),
        },
    )
