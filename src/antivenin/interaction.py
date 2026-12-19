"""Execute Core Mermaid sequence calls against a checked Python snapshot."""

import random
import re
from dataclasses import dataclass, field
from inspect import Signature

from verifiedmark import Diagnostic

from .document import FunctionSpec, SequenceSource
from .errors import VerificationError
from .examples import FixtureData, checked_cell
from .invocations import CALL, Invocation, bind_invocation, invoke, parse_invocation
from .records import Records, from_python
from .value_types import Value, report_value
from .virtual_host import VirtualHost

PARTICIPANT = re.compile(r"(?:participant|actor)\s+([A-Za-z_][A-Za-z_0-9-]*)(?:\s+as\s+(.+))?")
ARROW = re.compile(r"([\w-]+?)\s*(-->>|->>)\s*([\w-]+)\s*:\s*(.+)")
NOTE = re.compile(r"Note\s+(?:over|left of|right of)\s+[^:]+:\s*stdout\s+(.+)")


@dataclass(frozen=True)
class SequenceTarget:
    name: str
    alias: str | None
    exports: dict[str, FunctionSpec]
    data: FixtureData
    foreign: bool = False


@dataclass(frozen=True)
class Call:
    invocation: Invocation
    origin: str
    receiver: str
    target: str | None = None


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
    target_records: dict[str, Records] = field(default_factory=dict)


def parse_return(text: str, spec: FunctionSpec, data: FixtureData, line: int) -> Return:
    if text in {"_", "any"}:
        return Return(None, True)
    return Return(
        checked_cell(data, text, spec.signature.return_annotation, spec.overflow, line), False
    )


def parse_participant(text: str, participants: dict[str, str | None]) -> bool:
    match = PARTICIPANT.fullmatch(text)
    if match is None:
        return False
    alias = match[1]
    label = match[2].strip() if match[2] is not None else None
    if alias in participants:
        raise ValueError(f"Duplicate sequence participant {alias!r}.")
    participants[alias] = label
    return True


def _match_targets(identifier: str, targets: list[SequenceTarget]) -> list[SequenceTarget]:
    exact = [target for target in targets if identifier in {target.alias, target.name}]
    if exact:
        return exact
    return [target for target in targets if target.name.rsplit("/", 1)[-1] == identifier]


def resolve_target(
    receiver: str,
    fn_name: str,
    participants: dict[str, str | None],
    targets: list[SequenceTarget],
) -> SequenceTarget:
    label = participants.get(receiver)
    if label is not None:
        matches = _match_targets(label, targets)
        if not matches:
            raise ValueError(f"Unbound sequence participant {receiver!r} as {label!r}.")
        if len(matches) > 1:
            raise ValueError(f"Ambiguous sequence participant {receiver!r} as {label!r}.")
        return matches[0]
    direct = _match_targets(receiver, targets)
    if len(direct) == 1:
        return direct[0]
    if len(direct) > 1:
        raise ValueError(f"Ambiguous sequence participant {receiver!r}.")
    providers = [target for target in targets if fn_name in target.exports]
    if len(providers) == 1 and providers[0].alias is None:
        return providers[0]
    if len(providers) > 1:
        raise ValueError(f"Ambiguous or unbound sequence receiver {receiver!r} for {fn_name!r}.")
    raise ValueError(f"Unbound sequence receiver {receiver!r} for {fn_name!r}.")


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


def validate_sequence_shape(
    source: SequenceSource, exports: dict[str, Signature], *, has_imports: bool = False
) -> None:
    participants: dict[str, str | None] = {}
    pending = None
    calls = 0
    try:
        for text in sequence_lines(source):
            if parse_participant(text, participants) or NOTE.fullmatch(text):
                continue
            pending, called = _validate_arrow(text, exports, pending, has_imports)
            calls += int(called)
        if pending is not None or not calls:
            raise ValueError("A sequence needs complete call and return pairs.")
    except (TypeError, ValueError) as error:
        raise VerificationError(str(error), stage="parse", line=source.line) from error


def _validate_arrow(
    text: str,
    exports: dict[str, Signature],
    pending: tuple[str, str] | None,
    has_imports: bool,
) -> tuple[tuple[str, str] | None, bool]:
    arrow = ARROW.fullmatch(text)
    if arrow is None:
        raise ValueError(f"Unsupported Mermaid step {text!r}.")
    origin, operator, receiver, payload = arrow.groups()
    if operator == "->>":
        call = CALL.fullmatch(payload)
        if pending is not None or call is None:
            raise ValueError("Expected a call to an exported function.")
        if not has_imports:
            if call[1] not in exports:
                raise ValueError("Expected a call to a local exported function.")
            bind_invocation(exports[call[1]], call[2])
        return (receiver, origin), True
    if pending == (origin, receiver):
        return None, False
    raise ValueError("Sequence return does not match its call.")


def compile_sequence(
    source: SequenceSource,
    specs: list[FunctionSpec],
    data: FixtureData,
    *,
    module_name: str = "",
    imported_targets: tuple[SequenceTarget, ...] = (),
) -> Sequence:
    local = SequenceTarget(module_name, None, {spec.function.name: spec for spec in specs}, data)
    targets = [local, *imported_targets]
    lines = sequence_lines(source)
    try:
        steps = sequence_steps(lines, targets, data, source.line)
    except (ValueError, TypeError) as error:
        raise VerificationError(
            f"Sequence {source.label!r}: {error}", stage="parse", line=source.line
        ) from error
    target_records = {
        target.alias: target.data.records
        for target in imported_targets
        if target.alias is not None and not target.foreign
    }
    return Sequence(
        source.label, source.line, source.seed or 0, data.records, steps, target_records
    )


def sequence_steps(
    lines: list[str], targets: list[SequenceTarget], data: FixtureData, line: int
) -> list[Call | Return | Stdout]:
    participants: dict[str, str | None] = {}
    steps: list[Call | Return | Stdout] = []
    pending: tuple[Call, SequenceTarget] | None = None
    for text in lines:
        if parse_participant(text, participants):
            continue
        if note := NOTE.fullmatch(text):
            if not steps:
                raise ValueError("A stdout assertion needs a preceding call.")
            steps.append(Stdout(data.cell(note[1], bytes, line)))
            continue
        step, pending = _compile_arrow(text, participants, targets, pending, line)
        steps.append(step)
    if pending is not None or not steps:
        raise ValueError("A sequence needs complete call and return pairs.")
    return steps


def _compile_arrow(
    text: str,
    participants: dict[str, str | None],
    targets: list[SequenceTarget],
    pending: tuple[Call, SequenceTarget] | None,
    line: int,
) -> tuple[Call | Return, tuple[Call, SequenceTarget] | None]:
    arrow = ARROW.fullmatch(text)
    if arrow is None:
        raise ValueError(f"Unsupported Mermaid step {text!r}.")
    origin, operator, receiver, payload = arrow.groups()
    if operator == "->>":
        call = CALL.fullmatch(payload)
        if pending is not None or call is None:
            raise ValueError("Expected a call to an exported function after the previous return.")
        target = resolve_target(receiver, call[1], participants, targets)
        if target.foreign:
            raise ValueError(
                f"Participant {receiver!r} targets foreign module {target.name!r} without a Python ABI."
            )
        if call[1] not in target.exports:
            raise ValueError(f"Participant {receiver!r} does not export {call[1]!r}.")
        invocation = parse_invocation(target.exports[call[1]], call[2], target.data, line)
        step = Call(invocation, origin, receiver, target.alias)
        return step, (step, target)
    if pending is None or (pending[0].receiver, pending[0].origin) != (origin, receiver):
        raise ValueError("Sequence return does not match its call.")
    call_step, target = pending
    return (
        parse_return(payload, target.exports[call_step.invocation.function], target.data, line),
        None,
    )


def run_sequence(
    sequence: Sequence,
    namespace: dict,
    spec: str,
    imported_namespaces: dict[str, dict] | None = None,
) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(sequence.seed), clock_ms=sequence.seed)
    actual = None
    for step in sequence.steps:
        if isinstance(step, Call):
            target_ns = (
                namespace if step.target is None else (imported_namespaces or {})[step.target]
            )
            records = (
                sequence.records if step.target is None else sequence.target_records[step.target]
            )
            try:
                host.stdout = b""
                actual = from_python(invoke(step.invocation, target_ns, host), records, target_ns)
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
