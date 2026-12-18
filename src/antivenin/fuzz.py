"""Execute deterministic Core properties and preserve failing seeds and inputs."""

import random
import re
from dataclasses import dataclass
from inspect import Parameter, Signature
from types import NoneType

from verifiedmark import Diagnostic, SpecFuzz

from .arithmetic import accepts_value
from .concrete import ConcreteCalls, solver_definitions, typed_literal
from .contract import Expression
from .document import FunctionSpec
from .errors import VerificationError
from .fuzz_generators import Generator, parse_generator
from .logic import Term, conjunction, literal
from .proof import query
from .records import Records, as_python, from_python
from .value_types import Value, report_inputs, report_value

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
    parameters = spec.signature.parameters
    needed = {param.name for param in parameters.values() if param.default is Parameter.empty}
    direct = needed <= item.generators.keys() <= parameters.keys()
    generators = {
        name: parse_generator(
            directive, parameters[name].annotation if direct else None, line, spec.overflow
        )
        for name, directive in item.generators.items()
    }
    if item.runs < 2 and any(gen.varied for gen in generators.values()):
        raise VerificationError(
            "Covering both endpoints requires two runs.", stage="parse", line=line
        )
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
            expression, symbols, line, spec.overflow, records, call=ConcreteCalls(exports, records)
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
    fuzz: Fuzz, namespace: dict, seed: int, z3: str
) -> tuple[Term, dict[str, Value], Value]:
    randomizer = random.Random(seed)
    arguments = {
        name: generator.sample(seed, randomizer) for name, generator in fuzz.generators.items()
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
            arguments.setdefault(name, param.default)
            names[name] = typed_literal(arguments[name], param.annotation, fuzz.records)
        try:
            actual = invoke_enclosing(fuzz, namespace, arguments)
        except (ArithmeticError, ValueError, TypeError):
            return literal(False), arguments, None
        if not accepts_value(fuzz.signature.return_annotation, fuzz.overflow, actual):
            return literal(False), arguments, actual
        names["result"] = typed_literal(actual, fuzz.signature.return_annotation, fuzz.records)
    calls = ConcreteCalls(fuzz.exports, fuzz.records, namespace, z3)
    properties = [
        Expression(prop, names, fuzz.line, fuzz.overflow, fuzz.records, call=calls).parse()
        for prop in fuzz.properties
    ]
    checks = [Term(bool, check.formula) for term in properties for check in term.checks]
    verdict = conjunction([*checks, *(term.without_checks() for term in properties)])
    return verdict, arguments, actual


def invoke_enclosing(fuzz: Fuzz, namespace: dict, arguments: dict[str, Value]) -> Value:
    positional = [
        as_python(arguments[param.name], namespace)
        for param in fuzz.signature.parameters.values()
        if param.kind is Parameter.POSITIONAL_ONLY
    ]
    keywords = {
        param.name: as_python(arguments[param.name], namespace)
        for param in fuzz.signature.parameters.values()
        if param.kind is not Parameter.POSITIONAL_ONLY
    }
    return from_python(namespace[fuzz.function](*positional, **keywords), fuzz.records, namespace)


def run_fuzz(fuzz: Fuzz, namespace: dict, z3: str, spec: str) -> tuple[int, Diagnostic | None]:
    rows = [evaluate(fuzz, namespace, seed, z3) for seed in range(fuzz.runs)]
    declarations = "".join(
        f"(define-fun fuzz{index} () Bool {term.smt})\n"
        for index, (term, *_rest) in enumerate(rows)
    )
    variables = " ".join(f"fuzz{index}" for index in range(len(rows)))
    output = query(
        z3,
        f"(set-logic ALL)\n{solver_definitions(fuzz.records)}{declarations}"
        f"(check-sat)\n(get-value ({variables}))\n",
    )
    verdicts = {int(index): result for index, result in VERDICT.findall(output)}
    if not output.startswith("sat\n") or set(verdicts) != set(range(len(rows))):
        raise VerificationError(
            "Could not decode concrete fuzz verdicts.", stage="tool", line=fuzz.line
        )
    for seed, (_, inputs, actual) in enumerate(rows):
        if verdicts[seed] == "false":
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
    return len(rows), None
