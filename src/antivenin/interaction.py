"""Execute Core Mermaid sequence calls against a checked Python snapshot."""

import random
import re
from dataclasses import dataclass
from inspect import Signature

from verifiedmark import Diagnostic

from .document import FunctionSpec, SequenceSource
from .errors import VerificationError
from .examples import FixtureData, checked_cell
from .invocations import CALL, Invocation, bind_invocation, invoke, parse_invocation
from .records import Records, from_python
from .value_types import Value, report_value
from .virtual_host import VirtualHost

PARTICIPANT = re.compile(r"(?:participant|actor)\s+[A-Za-z_][A-Za-z_0-9]*(?:\s+as\s+.+)?")
ARROW = re.compile(r"([\w-]+?)\s*(-->>|->>)\s*([\w-]+)\s*:\s*(.+)")
NOTE = re.compile(r"Note\s+(?:over|left of|right of)\s+[^:]+:\s*stdout\s+(.+)")


@dataclass(frozen=True)
class Call:
    invocation: Invocation
    origin: str
    receiver: str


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


def parse_return(text: str, spec: FunctionSpec, data: FixtureData, line: int) -> Return:
    if text in {"_", "any"}:
        return Return(None, True)
    return Return(
        checked_cell(data, text, spec.signature.return_annotation, spec.overflow, line), False
    )


def sequence_lines(source: SequenceSource) -> list[str]:
    lines = [
        text.strip()
        for text in source.diagram
        if text.strip() and not text.strip().startswith("%%")
    ]
    if not lines or lines[0] != "sequenceDiagram":
        raise VerificationError(
            "Expected a Mermaid sequenceDiagram.", stage="parse", line=source.line
        )
    return lines[1:]


def validate_sequence_shape(source: SequenceSource, exports: dict[str, Signature]) -> None:
    pending = None
    calls = 0
    try:
        for text in sequence_lines(source):
            if PARTICIPANT.fullmatch(text) or NOTE.fullmatch(text):
                continue
            arrow = ARROW.fullmatch(text)
            if arrow is None:
                raise ValueError(f"Unsupported Mermaid step {text!r}.")
            origin, operator, receiver, payload = arrow.groups()
            if operator == "->>":
                call = CALL.fullmatch(payload)
                if pending is not None or call is None or call[1] not in exports:
                    raise ValueError("Expected a call to a local exported function.")
                bind_invocation(exports[call[1]], call[2])
                pending = receiver, origin
                calls += 1
            elif pending == (origin, receiver):
                pending = None
            else:
                raise ValueError("Sequence return does not match its call.")
        if pending is not None or not calls:
            raise ValueError("A sequence needs complete call and return pairs.")
    except (TypeError, ValueError) as error:
        raise VerificationError(str(error), stage="parse", line=source.line) from error


def compile_sequence(
    source: SequenceSource, specs: list[FunctionSpec], data: FixtureData
) -> Sequence:
    exports = {spec.function.name: spec for spec in specs}
    lines = sequence_lines(source)
    try:
        steps = sequence_steps(lines, exports, data, source.line)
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
            pending = Call(
                parse_invocation(exports[call[1]], call[2], data, line), origin, receiver
            )
            steps.append(pending)
        else:
            if pending is None or (pending.receiver, pending.origin) != (origin, receiver):
                raise ValueError("Sequence return does not match its call.")
            steps.append(parse_return(payload, exports[pending.invocation.function], data, line))
            pending = None
    if pending is not None or not steps:
        raise ValueError("A sequence needs complete call and return pairs.")
    return steps


def run_sequence(sequence: Sequence, namespace: dict, spec: str) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(sequence.seed), clock_ms=sequence.seed)
    actual = None
    for step in sequence.steps:
        if isinstance(step, Call):
            try:
                host.stdout = b""
                actual = from_python(
                    invoke(step.invocation, namespace, host), sequence.records, namespace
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
