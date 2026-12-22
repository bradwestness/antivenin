"""Check executable Markdown syntax before resolving dependencies."""

from inspect import Signature

from verifiedmark import SpecDocument
from verifiedmark.parser import CORE_CAPABILITIES

from .constants import constants_for
from .contract import Expression
from .document import MarkdownAdapter
from .errors import VerificationError
from .examples import validate_table_headers
from .fuzz_generators import parse_generator
from .interaction import validate_sequence_shape
from .invocations import CALL, bind_invocation
from .scenarios import (
    ADVANCE,
    Seed,
    setup_step,
    validate_assertion,
    validate_setup_clause,
)
from .state_machine import parse_diagram, validate_graph


def validate_executable_syntax(document: SpecDocument, markdown: MarkdownAdapter) -> None:
    for ref in document.imports:
        if set(ref.allow) - CORE_CAPABILITIES:
            raise VerificationError(
                "Unknown capability in import allowlist.", stage="parse", line=ref.line
            )
    exports = {item.name: markdown.signatures[item.line] for item in document.functions}
    validate_diagrams(document, markdown, exports)
    constants = constants_for(document)
    for item in document.functions:
        validate_function_syntax(item, markdown, exports)
        validate_balanced_bool_examples(document, item, exports[item.name], constants)
        for fuzz_block, line in zip(item.fuzz, markdown.fuzz.get(item.line, ()), strict=True):
            parsed_gens = [
                parse_generator(generator, None, line, document.limits.overflow, constants)
                for generator in markdown.generators[line].values()
            ]
            if fuzz_block.runs == 1 and any(gen.has_distinct_endpoints for gen in parsed_gens):
                raise VerificationError(
                    "A 1-run Fuzz block cannot cover distinct generator endpoints.",
                    stage="parse",
                    line=line,
                )
        for case, line in zip(item.cases, markdown.cases.get(item.line, ()), strict=True):
            if missing := markdown.fenced_cases.get(line, set()) - case.bindings.keys():
                raise VerificationError(
                    f"Missing fenced Case values for {sorted(missing)}.", stage="parse", line=line
                )
    for invariant in document.invariants:
        validate_expression(invariant.expression, invariant.line)


def validate_balanced_bool_examples(
    document: SpecDocument, item, signature: Signature, constants: dict
) -> None:
    if (
        document.document_kind != "behavior"
        or item.unchecked_reason is not None
        or signature.return_annotation is not bool
        or any(clause.kind in {"returns", "when_returns"} for clause in item.contracts)
        or item.scenarios
        or item.fuzz
        or item.simulate
        or document.state_machines
        or document.sequences
    ):
        return
    outcomes: set[bool] = set()
    if item.examples is not None:
        headers = [header.strip().strip("`") for header in item.examples.headers]
        if "returns" in headers:
            col = headers.index("returns")
            for row in item.examples.rows:
                if col < len(row):
                    _record_bool_outcome(row[col], constants, outcomes)
    for case in item.cases:
        if "returns" in case.bindings:
            _record_bool_outcome(case.bindings["returns"], constants, outcomes)
    if outcomes and outcomes != {True, False}:
        missing = "false" if True in outcomes else "true"
        raise VerificationError(
            f"bool export {item.name!r} verified by concrete examples only must cover both "
            f"'true' and 'false' outcomes (missing {missing!r}).",
            stage="parse",
            line=item.line,
        )


def _record_bool_outcome(raw: str, constants: dict, outcomes: set[bool]) -> None:
    token = raw.strip().strip("`").strip()
    low = token.lower()
    if low in {"true", "false"}:
        outcomes.add(low == "true")
    elif token in constants and type(constants[token]) is bool:
        outcomes.add(constants[token])


def validate_diagrams(
    document: SpecDocument, markdown: MarkdownAdapter, exports: dict[str, Signature]
) -> None:
    if "topology" in markdown.sections and not document.topology:
        raise VerificationError("Topology requires a Mermaid flowchart.", stage="parse")
    for sequence in markdown.sequences:
        validate_sequence_shape(sequence, exports, has_imports=bool(document.imports))
    if len(document.state_machines) != len(markdown.state_machines):
        raise VerificationError("Each state machine needs one Mermaid fence.", stage="parse")
    for machine, line in zip(document.state_machines, markdown.state_machines, strict=True):
        try:
            validate_graph(parse_diagram(machine.mermaid))
        except ValueError as error:
            raise VerificationError(str(error), stage="parse", line=line) from error


def validate_function_syntax(
    item, markdown: MarkdownAdapter, exports: dict[str, Signature]
) -> None:
    if item.examples is not None:
        validate_table_headers(
            item.examples.headers, exports[item.name], markdown.tables[item.line][0]
        )
    for scenario, lines in zip(item.scenarios, markdown.scenarios.get(item.line, ()), strict=True):
        for step, line in zip(scenario.steps, lines[1:], strict=True):
            validate_scenario_step(step.kind, step.expression, line, exports)
    for clause in item.contracts:
        validate_expression(clause.expression, clause.line, allow_old=clause.kind != "given")
        if clause.condition:
            validate_expression(clause.condition, clause.line)

    for simulation, line in zip(item.simulate, markdown.simulate.get(item.line, ()), strict=True):
        validate_simulation_setup(simulation.given, line)
        for binding in simulation.bindings:
            validate_value_expression(binding.expression, binding.line)
    properties = (*item.fuzz, *item.simulate)
    lines = (*markdown.fuzz.get(item.line, ()), *markdown.simulate.get(item.line, ()))
    for block, line in zip(properties, lines, strict=True):
        for expression in block.properties:
            validate_expression(expression, line)


def validate_expression(text: str, line: int, *, allow_old: bool = False) -> None:
    Expression(text, {}, line, allow_old=allow_old, syntax_only=True).parse()


def validate_value_expression(text: str, line: int) -> None:
    Expression(text, {}, line, syntax_only=True).parse_value()


def validate_simulation_setup(clauses: list[str], line: int) -> None:
    try:
        for clause in clauses:
            if isinstance(setup_step(clause), Seed):
                raise ValueError("A simulation seed is supplied by its header.")
    except (ValueError, SyntaxError, TypeError) as error:
        raise VerificationError(str(error), stage="parse", line=line) from error


def validate_scenario_step(kind: str, text: str, line: int, exports: dict[str, Signature]) -> None:
    try:
        if kind == "given":
            validate_setup_clause(text)
        elif kind == "when":
            if ADVANCE.fullmatch(text):
                return
            if (call := CALL.fullmatch(text)) and call[1] in exports:
                bind_invocation(exports[call[1]], call[2])
                return
            raise ValueError("A scenario When must call an exported function or advance_clock.")
        else:
            validate_assertion(text)
    except (ValueError, SyntaxError, TypeError) as error:
        raise VerificationError(str(error), stage="parse", line=line) from error
