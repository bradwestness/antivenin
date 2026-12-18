"""Replayable Core simulations for the draft virtual Python ports."""

import ast
import random
from dataclasses import dataclass

from verifiedmark import Diagnostic, SpecSimulate

from .document import FunctionSpec
from .errors import VerificationError
from .scenarios import Clock, Invoke, Row, VirtualHost, expression_value, invoke, parse_step
from .signature import ports_for
from .value_types import Port, Value, accepts, report_inputs, report_value


@dataclass(frozen=True)
class Assertion:
    call: Invoke
    expected: Value


@dataclass(frozen=True)
class Simulation:
    name: str
    line: int
    seed_start: int
    seeds: int
    ports: dict[str, Port]
    setup: list[Clock | Row]
    assertions: list[Assertion]


@dataclass(frozen=True)
class Replay:
    values: tuple[Value, ...]
    stdout: str
    effects: tuple[str, ...]
    clock_ms: int | None
    rows: tuple[tuple[int, int], ...]


def compile_simulation(spec: FunctionSpec, block: SpecSimulate, line: int) -> Simulation:
    ports = ports_for(spec.signature)
    setup = []
    assertions = []
    try:
        if block.faults:
            raise ValueError(
                "The Python draft supports deterministic seeded simulations without faults."
            )
        for given in block.given:
            step = parse_step(spec, "given", given, ports)
            if not isinstance(step, (Clock, Row)):
                raise ValueError("Expected a simulation pre-state clause.")
            setup.append(step)
        for text in block.properties:
            match ast.parse(text, mode="eval").body:
                case ast.Compare(left=ast.Call() as call, ops=[ast.Eq()], comparators=[right]):
                    expected = expression_value(right)
                    if not accepts(spec.signature.return_annotation, expected):
                        raise ValueError("Simulation assertion must match the return type.")
                    assertions.append(Assertion(invoke(spec, ast.unparse(call), ports), expected))
                case _:
                    raise ValueError("Expected a function call compared with a scalar result.")
    except (SyntaxError, ValueError, TypeError) as error:
        raise VerificationError(str(error), stage="parse", line=line) from error
    return Simulation(
        spec.function.name, line, block.seed_start, block.seeds, ports, setup, assertions
    )


def simulations_for(spec: FunctionSpec) -> list[Simulation]:
    return [
        compile_simulation(spec, block, line)
        for block, line in zip(spec.function.simulate, spec.simulate_lines, strict=True)
    ]


def execute(plan: Simulation, namespace: dict, seed: int) -> Replay:
    host = VirtualHost(rng=random.Random(seed))
    for step in plan.setup:
        host.apply_setup(step)
    ports = {name: getattr(host, port.parameter) for name, port in plan.ports.items()}
    values = []
    for assertion in plan.assertions:
        call = assertion.call
        values.append(namespace[plan.name](*call.args, **call.kwargs, **ports))
    # Source confinement only allows modeled capability calls. No profile port
    # writes to stdout, so the virtual stdout stream is empty.
    return Replay(
        tuple(values), "", tuple(host.calls), host.clock_ms, tuple(sorted(host.rows.items()))
    )


def failure(plan: Simulation, spec: str, seed: int, message: str, **extra) -> Diagnostic:
    return Diagnostic(
        "simulate",
        message,
        spec=spec,
        line=plan.line,
        target=plan.name,
        witness={"kind": "simulate", "seed": seed, **extra},
    )


def run_simulation(plan: Simulation, namespace: dict, spec: str) -> tuple[int, Diagnostic | None]:
    for offset in range(plan.seeds):
        seed = plan.seed_start + offset
        try:
            replay = execute(plan, namespace, seed)
            if offset == 0 and replay != execute(plan, namespace, seed):
                return 1, failure(plan, spec, seed, "First seed replay diverged.")
        except VerificationError as error:
            return offset + 1, failure(plan, spec, seed, str(error))
        for actual, assertion in zip(replay.values, plan.assertions, strict=True):
            if type(actual) is not type(assertion.expected) or actual != assertion.expected:
                return offset + 1, failure(
                    plan,
                    spec,
                    seed,
                    "Simulation assertion failed.",
                    inputs={
                        "args": [report_value(arg) for arg in assertion.call.args],
                        "kwargs": report_inputs(assertion.call.kwargs),
                    },
                    expected=report_value(assertion.expected),
                    actual=report_value(actual),
                )
    return plan.seeds, None
