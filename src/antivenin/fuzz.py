"""Execute deterministic Core properties and preserve failing seeds and inputs."""

import random
import re
from dataclasses import dataclass
from inspect import Parameter, Signature
from types import NoneType

from verifiedmark import Diagnostic, SpecFuzz

from .arithmetic import accepts_value
from .concrete import ConcreteCalls, solver_definitions, typed_literal
from .contract import TOKEN, Expression
from .document import FunctionSpec
from .errors import VerificationError
from .fuzz_generators import Generator, parse_generator
from .indexed import collection_definitions
from .logic import Term, conjunction, literal
from .records import Records, VariantUnion, as_python, from_python
from .signature import ports_for
from .solver import SolverInput, query, status
from .value_types import Value, payload_type, report_inputs, report_value
from .virtual_host import VirtualHost

VERDICT = re.compile(r"\(fuzz([0-9]+)\s+(true|false)\)")


@dataclass(frozen=True)
class Fuzz:
    function: str
    signature: Signature
    line: int
    runs: int
    generators: dict[str, Generator]
    properties: list[str]
    constants: dict[str, Value]
    overflow: str
    exports: dict[str, FunctionSpec]
    records: Records
    invoke_enclosing: bool


def compile_fuzz(
    spec: FunctionSpec,
    item: SpecFuzz,
    line: int,
    constants: dict[str, Value],
    exports: dict[str, FunctionSpec],
    records: Records,
) -> Fuzz:
    ports = ports_for(spec.signature)
    parameters = {
        name: param for name, param in spec.signature.parameters.items() if name not in ports
    }
    needed = {param.name for param in parameters.values() if param.default is Parameter.empty}
    direct = uses_result(item.properties) and needed <= item.generators.keys() <= parameters.keys()
    generators = {
        name: parse_generator(
            directive,
            parameters[name].annotation if direct else None,
            line,
            spec.overflow,
            constants,
        )
        for name, directive in item.generators.items()
    }
    symbols = {name: literal(value) for name, value in constants.items()}
    symbols.update(
        {name: Term(generator.kind, f"symbol_{name}") for name, generator in generators.items()}
    )
    if direct:
        for param in parameters.values():
            symbols[param.name] = symbolic(param.annotation, param.name)
        symbols["result"] = symbolic(spec.signature.return_annotation, "result")
    for expression in item.properties:
        Expression(
            expression,
            symbols,
            line,
            spec.overflow,
            records,
            call=ConcreteCalls(exports, records, allow_ports=True),
        ).parse()
    return Fuzz(
        spec.function.name,
        spec.signature,
        line,
        item.runs,
        generators,
        item.properties,
        constants,
        spec.overflow,
        exports,
        records,
        direct,
    )


def uses_result(properties: list[str]) -> bool:
    for expression in properties:
        previous = ""
        for token in TOKEN.findall(expression):
            if token == "result" and previous != ".":
                return True
            previous = token
    return False


def symbolic(kind, name: str) -> Term:
    return literal(None) if kind is NoneType else Term(kind, f"symbol_{name}")


def fuzz_for(
    spec: FunctionSpec, constants: dict[str, Value], specs: list[FunctionSpec], records: Records
) -> list[Fuzz]:
    exports = {export.function.name: export for export in specs}
    return [
        compile_fuzz(spec, item, line, constants, exports, records)
        for item, line in zip(spec.function.fuzz, spec.fuzz_lines, strict=True)
    ]


def evaluate(
    fuzz: Fuzz,
    namespace: dict,
    seed: int,
    z3: SolverInput,
    *,
    upper_endpoint: bool = False,
    nonempty: bool = False,
) -> tuple[Term, dict[str, Value], Value]:
    randomizer = random.Random(seed)
    host = VirtualHost(rng=random.Random(seed), clock_ms=seed)
    ports = ports_for(fuzz.signature)
    sample = 1 if upper_endpoint else seed
    arguments = {
        name: generator.sample(sample, randomizer, nonempty=nonempty)
        for name, generator in fuzz.generators.items()
    }
    names = {name: literal(value) for name, value in fuzz.constants.items()}
    names.update(
        {
            name: typed_literal(value, fuzz.generators[name].kind, fuzz.records)
            for name, value in arguments.items()
        }
    )
    actual = None
    if fuzz.invoke_enclosing:
        for name, param in fuzz.signature.parameters.items():
            if name not in ports:
                arguments.setdefault(name, param.default)
                names[name] = typed_literal(arguments[name], param.annotation, fuzz.records)
        try:
            actual = invoke_enclosing(fuzz, namespace, arguments, host)
        except (ArithmeticError, ValueError, TypeError):
            return literal(False), arguments, None
        if not accepts_result(fuzz, actual):
            return literal(False), arguments, actual
        names["result"] = typed_literal(actual, fuzz.signature.return_annotation, fuzz.records)
    calls = ConcreteCalls(fuzz.exports, fuzz.records, namespace, z3, host, allow_ports=True)
    properties = [
        Expression(
            prop, names, fuzz.line, fuzz.overflow, fuzz.records, call=calls, truth=calls.truth
        ).parse()
        for prop in fuzz.properties
    ]
    checks = [Term(bool, check.formula) for term in properties for check in term.checks]
    verdict = conjunction([*checks, *(term.without_checks() for term in properties)])
    return verdict, arguments, actual


def accepts_result(fuzz: Fuzz, actual: Value) -> bool:
    kind = fuzz.signature.return_annotation
    definition = fuzz.records.get(payload_type(kind) or kind)
    return accepts_value(kind, fuzz.overflow, actual) or (
        isinstance(definition, VariantUnion)
        and getattr(actual, "kind", None) in definition.variants
    )


def invoke_enclosing(
    fuzz: Fuzz, namespace: dict, arguments: dict[str, Value], host: VirtualHost
) -> Value:
    positional = [
        as_python(arguments[param.name], namespace)
        for param in fuzz.signature.parameters.values()
        if param.kind is Parameter.POSITIONAL_ONLY
    ]
    keywords = {
        param.name: as_python(arguments[param.name], namespace)
        for param in fuzz.signature.parameters.values()
        if param.kind is not Parameter.POSITIONAL_ONLY and param.name in arguments
    }
    keywords.update(
        {name: getattr(host, port.parameter) for name, port in ports_for(fuzz.signature).items()}
    )
    return from_python(namespace[fuzz.function](*positional, **keywords), fuzz.records, namespace)


def sampled_runs(fuzz: Fuzz, namespace: dict, z3: SolverInput):
    rows = [(seed, evaluate(fuzz, namespace, seed, z3)) for seed in range(fuzz.runs)]
    if any(gen.needs_nonempty_lower_sample for gen in fuzz.generators.values()):
        rows.append((0, evaluate(fuzz, namespace, 0, z3, nonempty=True)))
    return rows


def run_fuzz(
    fuzz: Fuzz, namespace: dict, z3: SolverInput, spec: str
) -> tuple[int, Diagnostic | None]:
    rows = sampled_runs(fuzz, namespace, z3)
    declarations = "".join(
        f"(define-fun fuzz{index} () Bool {term.smt})\n"
        for index, (_, (term, *_rest)) in enumerate(rows)
    )
    collections = collection_definitions(declarations)
    variables = " ".join(f"fuzz{index}" for index in range(len(rows)))
    header = f"(set-logic ALL)\n{solver_definitions(fuzz.records)}{collections}"
    output = query(z3, f"{header}{declarations}(check-sat)\n(get-value ({variables}))\n")
    verdicts = {int(index): result for index, result in VERDICT.findall(output)}
    if output.startswith("sat\n"):
        for index, (_, (term, *_rest)) in enumerate(rows):
            if index not in verdicts:
                verdict = status(z3, f"{header}(assert (not {term.smt}))\n")
                verdicts[index] = "true" if verdict == "unsat" else "false"
    if not output.startswith("sat\n") or set(verdicts) != set(range(len(rows))):
        raise VerificationError(
            "Could not decode concrete fuzz verdicts.", stage="tool", line=fuzz.line
        )
    for index, (seed, (_, inputs, actual)) in enumerate(rows):
        if verdicts[index] == "false":
            return seed + 1, Diagnostic(
                "scenario",
                "Fuzz property failed.",
                spec=spec,
                line=fuzz.line,
                target=fuzz.function,
                witness={
                    "kind": "fuzz",
                    "seed": seed,
                    "inputs": report_inputs(inputs),
                    "actual": report_value(actual),
                },
            )
    return fuzz.runs, None
