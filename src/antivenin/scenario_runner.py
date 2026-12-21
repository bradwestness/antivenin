"""Execute compiled Core scenarios against isolated virtual hosts."""

from __future__ import annotations

import random
from dataclasses import dataclass
from inspect import Parameter
from typing import TYPE_CHECKING

from verifiedmark import Diagnostic

from .concrete import ConcreteCalls, typed_literal
from .contract import Expression
from .errors import VerificationError
from .invocations import Invocation, invoke
from .logic import Term, conjunction, literal
from .records import from_python
from .signature import ports_for
from .solver import SolverInput
from .value_types import Value, report_value
from .virtual_host import Clock, File, Response, Row, Stdin, VirtualHost

if TYPE_CHECKING:
    from .scenarios import Expect, ExpectFailure, ExpectRequest, Scenario, ScenarioStep

MODELED_FAULTS: dict[type[BaseException], tuple[str, ...]] = {
    ValueError: ("value_error", "ValueError"),
    ZeroDivisionError: ("division_by_zero", "ZeroDivisionError"),
    KeyError: ("key_error", "KeyError"),
    RuntimeError: ("runtime_error", "RuntimeError"),
    OverflowError: ("overflow", "overflow_error", "OverflowError"),
    IndexError: ("index_error", "IndexError"),
}


@dataclass
class _ScenarioState:
    actual: Value = None
    has_return: bool = False
    last_call_request_start: int | None = None
    pending_fault: tuple[int, str, tuple[str, ...]] | None = None


def _as_bytes(item: Value) -> bytes:
    if isinstance(item, str):
        return item.encode("utf-8")
    if isinstance(item, bytes):
        return item
    raise ValueError("Expected a text or byte literal.")


def _preconditions_hold(
    step: Invocation, scenario: Scenario, namespace: dict, z3: SolverInput
) -> bool:
    fn_spec = scenario.specs.get(step.function)
    if fn_spec is None:
        return True
    given = [clause for clause in fn_spec.function.contracts if clause.kind == "given"]
    if not given:
        return True
    ports = ports_for(fn_spec.signature)
    bound = fn_spec.signature.bind(*step.args, **step.kwargs, **ports)
    bound.apply_defaults()
    names: dict[str, Term] = {k: literal(v) for k, v in scenario.constants.items()}
    for name, param in fn_spec.signature.parameters.items():
        if name in ports:
            continue
        raw = bound.arguments.get(name, param.default)
        if raw is Parameter.empty:
            return False
        names[name] = typed_literal(raw, param.annotation, scenario.records)
    try:
        terms = [
            Expression(
                clause.expression, names, clause.line, fn_spec.overflow, scenario.records
            ).parse()
            for clause in given
        ]
        checks = [Term(bool, check.formula) for term in terms for check in term.checks]
        verdict = conjunction([*checks, *(term.without_checks() for term in terms)])
        calls = ConcreteCalls(scenario.specs, scenario.records, namespace, z3, allow_ports=True)
        return calls.truth(verdict) is True
    except (VerificationError, OSError, ValueError, TypeError, KeyError):
        return False


def _invoke_step(
    step: Invocation,
    line: int,
    scenario: Scenario,
    namespace: dict,
    host: VirtualHost,
    state: _ScenarioState,
    spec: str,
    z3: SolverInput,
) -> Diagnostic | None:
    host.stdout = b""
    host.stderr = b""
    state.last_call_request_start = len(host.requests)
    state.actual = None
    state.has_return = False
    try:
        state.actual = from_python(invoke(step, namespace, host), scenario.records, namespace)
        state.has_return = True
        return None
    except BaseException as error:
        faults = MODELED_FAULTS.get(type(error))
        if faults is None:
            if isinstance(error, (VerificationError, ArithmeticError, ValueError, TypeError)):
                return scenario_diagnostic(scenario, spec, line, str(error))
            raise
        if not _preconditions_hold(step, scenario, namespace, z3):
            return scenario_diagnostic(
                scenario,
                spec,
                line,
                f"Invocation violated Given preconditions and raised {type(error).__name__}.",
            )
        state.pending_fault = (line, faults[0], faults)
        return None


def _check_expect_failure(
    step: ExpectFailure, line: int, scenario: Scenario, spec: str, state: _ScenarioState
) -> Diagnostic | None:
    if state.pending_fault is None:
        return scenario_diagnostic(
            scenario,
            spec,
            line,
            f"Expected invocation to fail with {step.fault!r}, but it returned normally.",
            step.fault,
            state.actual if state.has_return else None,
        )
    _, canonical, accepted = state.pending_fault
    state.pending_fault = None
    if step.fault not in accepted:
        return scenario_diagnostic(
            scenario,
            spec,
            line,
            f"Expected fault {step.fault!r}, got {canonical!r}.",
            step.fault,
            canonical,
        )
    return None


def run_scenario(
    namespace: dict, scenario: Scenario, spec: str, *, z3: SolverInput = "z3"
) -> Diagnostic | None:
    from .scenarios import ExpectFailure, Seed

    starting_clock = next(
        (step.value for _, step in scenario.steps if isinstance(step, Seed)), None
    )
    host = VirtualHost(rng=random.Random(scenario.seed), clock_ms=starting_clock)
    state = _ScenarioState()
    for line, step in scenario.steps:
        if isinstance(step, ExpectFailure):
            if diag := _check_expect_failure(step, line, scenario, spec, state):
                return diag
            continue
        if state.pending_fault is not None:
            return scenario_diagnostic(
                scenario,
                spec,
                state.pending_fault[0],
                f"Unhandled scenario fault {state.pending_fault[1]!r}.",
            )
        if diag := _run_normal_step(line, step, scenario, namespace, host, state, spec, z3):
            return diag
    if state.pending_fault is not None:
        return scenario_diagnostic(
            scenario,
            spec,
            state.pending_fault[0],
            f"Unhandled scenario fault {state.pending_fault[1]!r}.",
        )
    return None


def _run_normal_step(
    line: int,
    step: ScenarioStep,
    scenario: Scenario,
    namespace: dict,
    host: VirtualHost,
    state: _ScenarioState,
    spec: str,
    z3: SolverInput,
) -> Diagnostic | None:
    from .scenarios import Expect, Seed

    try:
        match step:
            case Seed():
                return None
            case Clock(ticks=ticks, advance=True):
                host.clock_ms = host.clock() + ticks
                return None
            case Clock() | Row(setup=True) | File(setup=True) | Response() | Stdin():
                host.apply_setup(step)
                return None
            case Invocation():
                return _invoke_step(step, line, scenario, namespace, host, state, spec, z3)
            case Expect(stdout=False, stderr=False) if not state.has_return:
                return scenario_diagnostic(
                    scenario, spec, line, "Cannot assert returns after a failed invocation."
                )
            case _:
                expected, observed = observe(step, host, state)
    except (VerificationError, ArithmeticError, ValueError, TypeError) as error:
        return scenario_diagnostic(scenario, spec, line, str(error))
    if type(observed) is not type(expected) or observed != expected:
        return scenario_diagnostic(
            scenario, spec, line, "Scenario assertion failed.", expected, observed
        )
    return None


def observe(step: Expect | Row | File | ExpectRequest, host: VirtualHost, state: _ScenarioState):
    from .scenarios import Expect, ExpectRequest

    if isinstance(step, Expect):
        observed = host.stderr if step.stderr else (host.stdout if step.stdout else state.actual)
        return (
            (True, step.value in _as_bytes(observed)) if step.contains else (step.value, observed)
        )
    if isinstance(step, Row):
        return step.value, host.rows.get(step.key)
    if isinstance(step, File):
        return step.value, host.files.get(step.path)
    assert isinstance(step, ExpectRequest)
    if step.count is not None:
        if step.last_call_only:
            if state.last_call_request_start is None:
                raise VerificationError(
                    "HTTP 'in last call' requires a preceding function invocation.",
                    stage="scenario",
                )
            pool = host.requests[state.last_call_request_start :]
        else:
            pool = host.requests
        return step.count, sum(
            1 for req in pool if req.method == step.method and req.url == step.url
        )
    observed = any(
        request.method == step.method
        and request.url == step.url
        and (step.body is None or step.body == request.body)
        for request in host.requests
    )
    return step.called, observed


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
