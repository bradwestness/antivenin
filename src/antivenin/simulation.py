"""Run Core simulation properties with isolated, replayable virtual hosts."""

import random
import struct
from dataclasses import dataclass
from pathlib import Path
from types import NoneType

from verifiedmark import Diagnostic, SpecSimulate

from .concrete import ConcreteCalls, typed_literal
from .contract import Expression
from .document import FunctionSpec
from .errors import VerificationError
from .logic import Term, literal
from .records import Records
from .scenarios import setup_step
from .solver import SolverInput
from .value_types import RecordValue, Value, report_value
from .virtual_host import Clock, File, Request, Response, Row, VirtualHost


@dataclass(frozen=True)
class Simulation:
    name: str
    line: int
    seed_start: int
    seeds: int
    setup: list[Clock | Row | File | Response]
    properties: list[str]
    overflow: str
    constants: dict[str, Value]
    exports: dict[str, FunctionSpec]
    records: Records
    bindings: tuple[tuple[str, str, int], ...] = ()


@dataclass(frozen=True)
class Replay:
    properties: tuple[bool, ...]
    values: tuple[Value, ...]
    stdout: tuple[bytes, ...]
    effects: tuple[str, ...]
    clock_ms: int | None
    rows: dict[int | str, int | bytes]
    files: dict[str, bytes]
    requests: tuple[Request, ...]


def replay_value(value: Value):
    if type(value) is float:
        return struct.pack(">d", value)
    if isinstance(value, RecordValue):
        return value.kind, tuple((name, replay_value(field)) for name, field in value.fields)
    return value


def same_replay(first: Replay, second: Replay) -> bool:
    return (
        tuple(map(replay_value, first.values)) == tuple(map(replay_value, second.values))
        and first.properties == second.properties
        and first.stdout == second.stdout
        and first.effects == second.effects
        and first.clock_ms == second.clock_ms
        and first.rows == second.rows
        and first.files == second.files
        and first.requests == second.requests
    )


def compile_simulation(
    spec: FunctionSpec,
    block: SpecSimulate,
    line: int,
    constants: dict[str, Value],
    exports: dict[str, FunctionSpec],
    records: Records,
) -> Simulation:
    setup = []
    try:
        if block.faults:
            raise ValueError("The Python profile defines no simulation fault extensions.")
        for given in block.given:
            step = setup_step(given)
            if not isinstance(step, (Clock, Row, File, Response)):
                raise ValueError(
                    "Expected a simulation pre-state clause. The header supplies the seed."
                )
            setup.append(step)
        names = {name: literal(value) for name, value in constants.items()}
        calls = ConcreteCalls(exports, records, allow_ports=True)
        bindings = _compile_bindings(block.bindings, names, spec.overflow, records, calls)
        for prop in block.properties:
            Expression(prop, names, line, spec.overflow, records, call=calls).parse()
    except (SyntaxError, ValueError, TypeError) as error:
        raise VerificationError(str(error), stage="parse", line=line) from error
    return Simulation(
        spec.function.name,
        line,
        block.seed_start,
        block.seeds,
        setup,
        block.properties,
        spec.overflow,
        constants,
        exports,
        records,
        bindings,
    )


def _compile_bindings(
    raw_bindings, names: dict[str, Term], overflow: str, records: Records, calls: ConcreteCalls
) -> tuple[tuple[str, str, int], ...]:
    seen: set[str] = set()
    compiled: list[tuple[str, str, int]] = []
    for binding in raw_bindings:
        if binding.name.lower() == "result":
            raise ValueError("Simulate 'let' binding must not use reserved name 'result'.")
        if binding.name in seen:
            raise ValueError(f"Duplicate Simulate 'let' binding {binding.name!r}.")
        seen.add(binding.name)
        term = Expression(
            binding.expression, names, binding.line, overflow, records, call=calls
        ).parse_value()
        names[binding.name] = (
            literal(None) if term.sort is NoneType else Term(term.sort, f"sim_let_{binding.name}")
        )
        compiled.append((binding.name, binding.expression, binding.line))
    return tuple(compiled)


def simulations_for(
    spec: FunctionSpec, specs: list[FunctionSpec], constants: dict[str, Value], records: Records
) -> list[Simulation]:
    exports = {item.function.name: item for item in specs}
    return [
        compile_simulation(spec, block, line, constants, exports, records)
        for block, line in zip(spec.function.simulate, spec.simulate_lines, strict=True)
    ]


def execute(plan: Simulation, namespace: dict, seed: int, z3: SolverInput) -> Replay:
    host = VirtualHost(rng=random.Random(seed), clock_ms=seed)
    for step in plan.setup:
        host.apply_setup(step)
    calls = ConcreteCalls(plan.exports, plan.records, namespace, z3, host, allow_ports=True)
    names = {name: literal(value) for name, value in plan.constants.items()}
    for name, expr, bind_line in plan.bindings:
        bound_term = Expression(
            expr, names, bind_line, plan.overflow, plan.records, call=calls, truth=calls.truth
        ).parse_value()
        evaluated = calls.evaluate([bound_term])
        if evaluated is None:
            raise ValueError(f"Simulation binding {name!r} failed.")
        names[name] = typed_literal(evaluated[0], bound_term.sort, plan.records)
    results = []
    for prop in plan.properties:
        predicate = Expression(
            prop,
            names,
            plan.line,
            plan.overflow,
            plan.records,
            call=calls,
            truth=calls.truth,
        ).parse()
        results.append(calls.truth(predicate) is True)
    return Replay(
        tuple(results),
        tuple(calls.observations),
        tuple(calls.output),
        tuple(host.calls),
        host.clock_ms,
        host.rows,
        host.files,
        tuple(host.requests),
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


def run_simulation(
    plan: Simulation, namespace: dict, spec: str, z3: SolverInput = "z3"
) -> tuple[int, Diagnostic | None]:
    for offset in range(plan.seeds):
        seed = plan.seed_start + offset
        try:
            replay = execute(plan, namespace, seed, z3)
            if offset == 0 and not same_replay(replay, execute(plan, namespace, seed, z3)):
                return 1, failure(plan, spec, seed, "First seed replay diverged.")
        except VerificationError as error:
            return offset + 1, error.diagnostic(Path(spec), target=plan.name, line=plan.line)
        except (ArithmeticError, ValueError, TypeError) as error:
            return offset + 1, failure(plan, spec, seed, str(error))
        for index, result in enumerate(replay.properties):
            if not result:
                return offset + 1, failure(
                    plan,
                    spec,
                    seed,
                    "Simulation property failed.",
                    inputs={"property": plan.properties[index]},
                    expected=True,
                    actual=False,
                    returns=[report_value(value) for value in replay.values],
                )
    return plan.seeds, None
