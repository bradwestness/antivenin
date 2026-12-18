"""Closed-world Mermaid transition and terminal checks over native Python enums."""

import re
from dataclasses import dataclass
from inspect import Parameter, signature
from itertools import product

from verifiedmark import Diagnostic, SpecStateMachine

from .document import FunctionSpec
from .errors import VerificationError
from .records import Enumeration, Record, Records, VariantUnion
from .value_types import NamedType

MARKER = "[*]"
STATE = re.compile(r"state\s+([A-Za-z_][A-Za-z_0-9]*)")
EDGE = re.compile(r"(\[\*\]|\w+)\s*-->\s*(\[\*\]|\w+)(?:\s*:\s*(\w+))?")


@dataclass
class Diagram:
    states: set[str]
    events: set[str]
    transitions: dict[tuple[str, str], str]
    initial: str | None
    terminals: set[str]


@dataclass(frozen=True)
class StateMachine:
    function: str
    line: int
    terminal_check: str | None
    states: Enumeration
    events: Enumeration
    accepted: Record
    rejected: Record
    destination: str
    diagram: Diagram


def parse_diagram(text: str) -> Diagram:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("%%")
    ]
    if not lines or lines[0] != "stateDiagram-v2":
        raise ValueError("Expected a Mermaid stateDiagram-v2.")
    diagram = Diagram(set(), set(), {}, None, set())
    for line in lines[1:]:
        if match := STATE.fullmatch(line):
            diagram.states.add(match[1])
        elif match := EDGE.fullmatch(line):
            add_edge(diagram, *match.groups())
        else:
            raise ValueError(f"Unsupported state machine statement {line!r}.")
    return diagram


def add_edge(diagram: Diagram, origin: str, target: str, event: str | None) -> None:
    if origin == MARKER and target != MARKER and event is None and diagram.initial is None:
        diagram.initial = target
        diagram.states.add(target)
        return
    if origin != MARKER and target == MARKER and event is None:
        diagram.terminals.add(origin)
        diagram.states.add(origin)
        return
    if origin == MARKER or target == MARKER or event is None:
        raise ValueError("Initial and terminal edges are unlabelled. Transitions require events.")
    if (origin, event) in diagram.transitions:
        raise ValueError(f"Multiple transitions from {origin!r} for event {event!r}.")
    diagram.states.update((origin, target))
    diagram.events.add(event)
    diagram.transitions[origin, event] = target


def validate_graph(diagram: Diagram) -> None:
    edges = [(start, end) for (start, _), end in diagram.transitions.items()]
    if any(start in diagram.terminals for start, _ in edges):
        raise ValueError("Terminal states cannot have outgoing transitions.")
    if diagram.initial is not None:
        unreachable = diagram.states - reachable({diagram.initial}, edges)
        if unreachable:
            raise ValueError(f"Unreachable states {sorted(unreachable)}.")
    if diagram.terminals:
        dead = diagram.states - reachable(diagram.terminals, [(end, start) for start, end in edges])
        if dead:
            raise ValueError(f"States without a path to a terminal {sorted(dead)}.")


def reachable(roots: set[str], edges: list[tuple[str, str]]) -> set[str]:
    found = roots.copy()
    while True:
        reached = found | {end for start, end in edges if start in found}
        if reached == found:
            return found
        found = reached


def compile_machine(
    block: SpecStateMachine, line: int, specs: list[FunctionSpec], records: Records
) -> StateMachine:
    exports = {spec.function.name: spec for spec in specs}
    try:
        target = block.target_method or (specs[0].function.name if len(specs) == 1 else None)
        if target not in exports:
            raise ValueError("Specify the exported transition function with Verify.")
        spec = exports[target]
        states, events, accepted, rejected, destination = transition_shapes(spec, block, records)
        diagram = parse_diagram(block.mermaid)
        if diagram.states != set(states.members) or diagram.events != set(events.members):
            raise ValueError("The diagram must cover exactly the declared state and event enums.")
        validate_graph(diagram)
        if block.terminal_check:
            terminal = exports.get(block.terminal_check)
            if terminal is None or term_signature(terminal) != ((states.kind,), bool):
                raise ValueError("Terminal check must take one state and return bool.")
        return StateMachine(
            target,
            line,
            block.terminal_check,
            states,
            events,
            accepted,
            rejected,
            destination,
            diagram,
        )
    except ValueError as error:
        raise VerificationError(str(error), stage="parse", line=line) from error


def term_signature(spec: FunctionSpec):
    return tuple(
        param.annotation for param in spec.signature.parameters.values()
    ), spec.signature.return_annotation


def transition_shapes(spec: FunctionSpec, block: SpecStateMachine, records: Records):
    parameters, returns = term_signature(spec)
    if len(parameters) != 2:
        raise ValueError("A transition takes a state and an event.")
    states, events = (records.get(kind) for kind in parameters)
    if not isinstance(states, Enumeration) or not isinstance(events, Enumeration):
        raise ValueError("Transition state and event arguments must be declared Enums.")
    result = records.get(returns)
    accepted = records.get(NamedType(block.accepted_variant or "Applied"))
    rejected = records.get(NamedType(block.rejected_variant or "Rejected"))
    if (
        not isinstance(result, VariantUnion)
        or not isinstance(accepted, Record)
        or not isinstance(rejected, Record)
    ):
        raise ValueError("A transition returns a union of accepted and rejected records.")
    if accepted is rejected or set(result.variants) != {accepted.kind, rejected.kind}:
        raise ValueError("Transition variants must match the accepted and rejected declarations.")
    destinations = [name for name, kind in accepted.fields.items() if kind == states.kind]
    if len(destinations) != 1:
        raise ValueError("An accepted transition must carry one destination state.")
    return states, events, accepted, rejected, destinations[0]


def invoke_transition(function, *values):
    parameters = signature(function).parameters.values()
    args, kwargs = [], {}
    for parameter, value in zip(parameters, values, strict=True):
        if parameter.kind is Parameter.KEYWORD_ONLY:
            kwargs[parameter.name] = value
        else:
            args.append(value)
    return function(*args, **kwargs)


def run_machine(machine: StateMachine, namespace: dict, spec: str) -> Diagnostic | None:
    states = namespace[machine.states.kind.name]
    events = namespace[machine.events.kind.name]
    diagram = machine.diagram
    for origin, event in product(machine.states.members, machine.events.members):
        destination = diagram.transitions.get((origin, event))
        try:
            value = invoke_transition(namespace[machine.function], states[origin], events[event])
        except (ArithmeticError, TypeError, ValueError) as error:
            return failure(
                machine, spec, f"Transition raised {type(error).__name__}.", origin, event
            )
        if destination is None and type(value) is namespace[machine.rejected.kind.name]:
            continue
        if destination is not None and type(value) is namespace[machine.accepted.kind.name]:
            if getattr(value, machine.destination) is states[destination]:
                continue
        message = f"Expected {'a rejection' if destination is None else destination} for {origin} + {event}."
        return failure(machine, spec, message, origin, event)
    if machine.terminal_check is not None:
        for origin in machine.states.members:
            expected = origin in diagram.terminals
            try:
                actual = invoke_transition(namespace[machine.terminal_check], states[origin])
            except (ArithmeticError, TypeError, ValueError) as error:
                return failure(
                    machine, spec, f"Terminal check raised {type(error).__name__}.", origin
                )
            if actual is not expected:
                return failure(
                    machine,
                    spec,
                    f"Terminal check disagrees with the diagram for {origin}.",
                    origin,
                )
    return None


def failure(
    machine: StateMachine, spec: str, message: str, state: str, event: str | None = None
) -> Diagnostic:
    inputs = {"state": state}
    if event is not None:
        inputs["event"] = event
    return Diagnostic(
        "scenario",
        message,
        spec=spec,
        target=machine.function,
        line=machine.line,
        witness={"kind": "scenario", "seed": 0, "inputs": inputs},
    )
