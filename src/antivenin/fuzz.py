"""Deterministic scalar generators and concrete Core property checks."""

import random
import re
from dataclasses import dataclass
from inspect import Parameter, Signature
from types import NoneType

from verifiedmark import Diagnostic, SpecFuzz

from .contract import Expression
from .document import FunctionSpec
from .errors import VerificationError
from .logic import DATATYPES, Term, conjunction, literal
from .proof import query
from .value_types import OPTIONALS, Value, report_inputs, report_value

RANGE = re.compile(r"int\((-?[0-9]+)\.\.=(-?[0-9]+)\)")
VERDICT = re.compile(r"\(fuzz([0-9]+)\s+(true|false)\)")


@dataclass(frozen=True)
class Generator:
    low: int | bool
    high: int | bool

    def sample(self, seed: int, randomizer: random.Random) -> Value:
        if seed == 0:
            return self.low
        if seed == 1:
            return self.high
        item = randomizer.randint(int(self.low), int(self.high))
        return bool(item) if type(self.low) is bool else item


@dataclass(frozen=True)
class Fuzz:
    function: str
    signature: Signature
    line: int
    runs: int
    generators: dict[str, Generator]
    properties: list[str]
    constants: dict[str, Value]


def generator(param: Parameter, directive: str, line: int) -> Generator:
    kind = OPTIONALS.get(param.annotation, param.annotation)
    if kind is bool and directive == "bool":
        return Generator(False, True)
    if kind is int and (bounds := RANGE.fullmatch(directive)):
        low, high = map(int, bounds.groups())
        if low <= high:
            return Generator(low, high)
    raise VerificationError(
        f"Unsupported generator {directive!r} for {param.name!r}.", stage="parse", line=line
    )


def compile_fuzz(
    spec: FunctionSpec, item: SpecFuzz, line: int, constants: dict[str, Value]
) -> Fuzz:
    parameters = spec.signature.parameters
    needed = {param.name for param in parameters.values() if param.default is Parameter.empty}
    if not needed <= item.generators.keys() <= parameters.keys():
        raise VerificationError(
            "Fuzz generators must name every required parameter.", stage="parse", line=line
        )
    generators = {
        name: generator(parameters[name], item.generators[name], line)
        for name in parameters
        if name in item.generators
    }
    if item.runs < 2 and any(gen.low != gen.high for gen in generators.values()):
        raise VerificationError(
            "Covering both endpoints requires two runs.", stage="parse", line=line
        )
    symbols = {name: literal(value) for name, value in constants.items()}
    for param in parameters.values():
        symbols[param.name] = (
            Term(param.annotation, f"symbol_{param.name}")
            if param.annotation is not NoneType
            else literal(None)
        )
    symbols["result"] = Term(spec.signature.return_annotation, "symbol_result")
    for expression in item.properties:
        Expression(expression, symbols, line).parse()
    return Fuzz(
        spec.function.name, spec.signature, line, item.runs, generators, item.properties, constants
    )


def fuzz_for(spec: FunctionSpec, constants: dict[str, Value]) -> list[Fuzz]:
    return [
        compile_fuzz(spec, item, line, constants)
        for item, line in zip(spec.function.fuzz, spec.fuzz_lines, strict=True)
    ]


def evaluate(fuzz: Fuzz, namespace: dict, seed: int) -> tuple[Term, dict[str, Value], Value]:
    randomizer = random.Random(seed)
    arguments = {
        name: fuzz.generators[name].sample(seed, randomizer)
        if name in fuzz.generators
        else param.default
        for name, param in fuzz.signature.parameters.items()
    }
    positional = [
        arguments[param.name]
        for param in fuzz.signature.parameters.values()
        if param.kind is Parameter.POSITIONAL_ONLY
    ]
    keywords = {
        param.name: arguments[param.name]
        for param in fuzz.signature.parameters.values()
        if param.kind is not Parameter.POSITIONAL_ONLY
    }
    actual = namespace[fuzz.function](*positional, **keywords)
    names = {name: literal(value) for name, value in {**fuzz.constants, **arguments}.items()}
    names["result"] = literal(actual)
    term = conjunction([Expression(prop, names, fuzz.line).parse() for prop in fuzz.properties])
    return term, arguments, actual


def run_fuzz(fuzz: Fuzz, namespace: dict, z3: str, spec: str) -> tuple[int, Diagnostic | None]:
    rows = [evaluate(fuzz, namespace, seed) for seed in range(fuzz.runs)]
    declarations = "".join(
        f"(define-fun fuzz{index} () Bool {term.smt})\n"
        for index, (term, *_rest) in enumerate(rows)
    )
    variables = " ".join(f"fuzz{index}" for index in range(len(rows)))
    output = query(
        z3, f"(set-logic ALL)\n{DATATYPES}{declarations}(check-sat)\n(get-value ({variables}))\n"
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
