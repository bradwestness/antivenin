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


class _BindingError(ValueError):
    """Raised when a Mermaid sequence participant target fails dependency resolution."""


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
    if not text.startswith(("participant ", "actor ")):
        return False
    match = PARTICIPANT.fullmatch(text)
    if match is None:
        raise ValueError(f"Malformed sequence participant declaration {text!r}.")
    alias = match[1]
    label = match[2].strip() if match[2] is not None else None
    if label == "":
        raise ValueError(f"Malformed sequence participant declaration {text!r}.")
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
    *,
    multi_receiver: bool = False,
) -> SequenceTarget:
    label = participants.get(receiver)
    if label is not None:
        matches = _match_targets(label, targets)
        if not matches:
            raise _BindingError(f"Unbound sequence participant {receiver!r} as {label!r}.")
        if len(matches) > 1:
            raise _BindingError(f"Ambiguous sequence participant {receiver!r} as {label!r}.")
        return matches[0]
    if multi_receiver:
        raise _BindingError(
            f"Ambiguous or unbound sequence receiver {receiver!r}; multi-receiver sequences "
            "require explicit `participant <Alias> as <module>` bindings."
        )
    direct = _match_targets(receiver, targets)
    if len(direct) == 1:
        return direct[0]
    if len(direct) > 1:
        raise _BindingError(f"Ambiguous sequence participant {receiver!r}.")
    providers = [target for target in targets if fn_name in target.exports]
    if len(providers) == 1 and providers[0].alias is None:
        return providers[0]
    if len(providers) > 1:
        raise _BindingError(f"Ambiguous or unbound sequence receiver {receiver!r} for {fn_name!r}.")
    raise _BindingError(f"Unbound sequence receiver {receiver!r} for {fn_name!r}.")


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
    pending: list[tuple[str, str]] = []
    calls: list[tuple[str, str, str]] = []
    try:
        for text in sequence_lines(source):
            if parse_participant(text, participants) or NOTE.fullmatch(text):
                continue
            call = _validate_arrow(text, pending)
            if call is not None:
                calls.append(call)
        if not calls:
            raise ValueError("A sequence needs at least one call.")
        receivers = {receiver for receiver, _, _ in calls}
        has_explicit = any(target is not None for target in participants.values())
        if not has_imports and not has_explicit and len(receivers) == 1:
            for _, fn_name, raw_args in calls:
                if fn_name not in exports:
                    raise ValueError("Expected a call to a local exported function.")
                bind_invocation(exports[fn_name], raw_args)
    except (TypeError, ValueError) as error:
        raise VerificationError(str(error), stage="parse", line=source.line) from error


def _validate_arrow(text: str, pending: list[tuple[str, str]]) -> tuple[str, str, str] | None:
    arrow = ARROW.fullmatch(text)
    if arrow is None:
        raise ValueError(f"Unsupported Mermaid step {text!r}.")
    origin, operator, receiver, payload = arrow.groups()
    if operator == "->>":
        call = CALL.fullmatch(payload)
        if call is None:
            raise ValueError("Expected a call to an exported function.")
        pending.append((receiver, origin))
        return receiver, call[1], call[2]
    if pending and pending[-1] == (origin, receiver):
        pending.pop()
        return None
    raise ValueError("Sequence return does not match its call.")


def validate_sequence_bindings(
    source: SequenceSource,
    module_name: str,
    export_names: set[str],
    imported_targets: tuple[SequenceTarget, ...] = (),
) -> None:
    """Resolve Mermaid sequence participant bindings at the dependencies stage."""
    placeholder = {name: None for name in export_names}
    local = SequenceTarget(module_name, None, placeholder, FixtureData(source_path := None, {}))  # type: ignore[arg-type]
    del source_path
    targets = [local, *imported_targets]
    participants: dict[str, str | None] = {}
    calls: list[tuple[str, str]] = []
    for text in sequence_lines(source):
        if parse_participant(text, participants) or NOTE.fullmatch(text):
            continue
        arrow = ARROW.fullmatch(text)
        if arrow is not None and arrow[2] == "->>":
            call = CALL.fullmatch(arrow[4])
            if call is not None:
                calls.append((arrow[3], call[1]))
    multi = len({receiver for receiver, _ in calls}) > 1
    try:
        for receiver, fn_name in calls:
            target = resolve_target(receiver, fn_name, participants, targets, multi_receiver=multi)
            if target.foreign:
                raise _BindingError(
                    f"Participant {receiver!r} targets foreign module {target.name!r} "
                    "without a Python ABI."
                )
    except _BindingError as error:
        raise VerificationError(
            f"Sequence {source.label!r}: {error}", stage="dependencies", line=source.line
        ) from error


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
    except _BindingError as error:
        raise VerificationError(
            f"Sequence {source.label!r}: {error}", stage="dependencies", line=source.line
        ) from error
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


def _sequence_receivers(lines: list[str]) -> set[str]:
    receivers: set[str] = set()
    for text in lines:
        arrow = ARROW.fullmatch(text)
        if arrow is not None and arrow[2] == "->>":
            receivers.add(arrow[3])
    return receivers


def sequence_steps(
    lines: list[str], targets: list[SequenceTarget], data: FixtureData, line: int
) -> list[Call | Return | Stdout]:
    participants: dict[str, str | None] = {}
    steps: list[Call | Return | Stdout] = []
    pending: list[tuple[Call, SequenceTarget]] = []
    multi = len(_sequence_receivers(lines)) > 1
    for text in lines:
        if parse_participant(text, participants):
            continue
        if note := NOTE.fullmatch(text):
            if not steps:
                raise ValueError("A stdout assertion needs a preceding call.")
            steps.append(Stdout(data.cell(note[1], bytes, line)))
            continue
        steps.append(_compile_arrow(text, participants, targets, pending, line, multi))
    if not steps:
        raise ValueError("A sequence needs at least one call.")
    return steps


def _compile_arrow(
    text: str,
    participants: dict[str, str | None],
    targets: list[SequenceTarget],
    pending: list[tuple[Call, SequenceTarget]],
    line: int,
    multi_receiver: bool,
) -> Call | Return:
    arrow = ARROW.fullmatch(text)
    if arrow is None:
        raise ValueError(f"Unsupported Mermaid step {text!r}.")
    origin, operator, receiver, payload = arrow.groups()
    if operator == "->>":
        call = CALL.fullmatch(payload)
        if call is None:
            raise ValueError("Expected a call to an exported function.")
        target = resolve_target(
            receiver, call[1], participants, targets, multi_receiver=multi_receiver
        )
        if target.foreign:
            raise _BindingError(
                f"Participant {receiver!r} targets foreign module {target.name!r} "
                "without a Python ABI."
            )
        if call[1] not in target.exports:
            raise ValueError(f"Participant {receiver!r} does not export {call[1]!r}.")
        invocation = parse_invocation(target.exports[call[1]], call[2], target.data, line)
        step = Call(invocation, origin, receiver, target.alias)
        pending.append((step, target))
        return step
    if not pending or (pending[-1][0].receiver, pending[-1][0].origin) != (origin, receiver):
        raise ValueError("Sequence return does not match its call.")
    call_step, target = pending.pop()
    return parse_return(payload, target.exports[call_step.invocation.function], target.data, line)


def run_sequence(
    sequence: Sequence,
    namespace: dict,
    spec: str,
    imported_namespaces: dict[str, dict] | None = None,
) -> Diagnostic | None:
    host = VirtualHost(rng=random.Random(sequence.seed), clock_ms=sequence.seed)
    results: list[Value] = []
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
            results.append(actual)
        elif isinstance(step, Return):
            actual = results.pop() if results else None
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
