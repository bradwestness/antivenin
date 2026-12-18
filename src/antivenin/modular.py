"""Instantiate a verified Python callee with caller arguments and a precondition."""

import re
from dataclasses import dataclass
from inspect import Signature
from types import NoneType

from .arithmetic import at_boundary
from .errors import VerificationError
from .logic import Term, conditional, conjunction, literal, sequence_checks, smt_sort
from .records import Record, Records, VariantUnion, ordered_records, shape_dependencies
from .safety import Requirement
from .value_types import OptionalType, Port, payload_type


@dataclass(frozen=True)
class Callee:
    name: str
    signature: Signature
    result: Term
    precondition: Term
    parameters: dict[str, Term]
    overflow: str
    records: Records
    host_terms: tuple[Term, ...]

    def in_schema(self, records: Records, line: int) -> None:
        for kind, definition in self.records.items():
            if records.get(kind) is not definition:
                raise VerificationError(
                    f"Call to {self.name!r} needs the linked Python type {kind.name!r}.",
                    stage="dependencies",
                    line=line,
                )

    def apply(
        self, args: list[Term], kwargs: dict[str, Term], host_terms: dict[str, Term], line: int
    ) -> Term:
        try:
            bound = self.signature.bind(*args, **kwargs)
            bound.apply_defaults()
        except TypeError as error:
            raise VerificationError(f"Invalid call to {self.name!r}: {error}", line=line) from error
        values = self.values(bound.arguments, line)
        names = {
            symbol.smt: values[name].smt
            for name, symbol in self.parameters.items()
            if symbol.sort is not NoneType
        }
        for symbol in self.host_terms:
            fresh = f"host{len(host_terms)}"
            host_terms[fresh] = Term(symbol.sort, fresh)
            names[symbol.smt] = fresh
        bindings = " ".join(f"({symbol} {value})" for symbol, value in names.items())
        checks = tuple(check for value in values.values() for check in value.checks)
        return self.instantiate_result(bindings, checks, line)

    def values(self, arguments: dict, line: int) -> dict[str, Term]:
        values = {}
        for name, param in self.signature.parameters.items():
            value = arguments[name]
            if isinstance(param.annotation, Port):
                if not isinstance(value, Term) or value.sort is not param.annotation:
                    raise VerificationError(
                        f"Call to {self.name!r} requires the matching {name!r} port.",
                        stage="capabilities",
                        line=line,
                    )
                continue
            term = value if isinstance(value, Term) else literal(value)
            definition = self.records.get(param.annotation)
            if isinstance(definition, VariantUnion):
                term = definition.wrap(term)
            values[name] = at_boundary(term, param.annotation, self.overflow, line)
        return values

    def instantiate_result(self, bindings: str, checks: tuple[Requirement, ...], line: int) -> Term:
        conditions = [
            Requirement(instantiate(check.formula, bindings), check.message, line)
            for check in self.precondition.checks
        ]
        conditions.append(
            Requirement(
                instantiate(self.precondition.smt, bindings),
                f"Call to {self.name!r} may violate its Given preconditions.",
                line,
            )
        )
        smt = "" if self.result.sort is NoneType else instantiate(self.result.smt, bindings)
        return Term(self.result.sort, smt, checks + tuple(conditions))


def instantiate(smt: str, bindings: str) -> str:
    return f"(let ({bindings}) {smt})" if bindings else smt


def callable_model(spec, names, paths, proof, domain) -> Callee:
    result = paths[-1].value
    for path in reversed(paths[:-1]):
        result = conditional(conjunction(list(path.guards)), path.value, result, spec.function.line)
    checks = tuple(
        Requirement(item.postcondition.smt, item.message, item.line) for item in proof.entry_checks
    ) + tuple(check for term in names.values() for check in sequence_checks(term))
    precondition = Term(bool, conjunction([domain, proof.given]).smt, checks)
    schema = proof.records.records if proof.records is not None else {}
    records = needed_schema(schema, (result, precondition, *names.values(), *proof.host_terms))
    return Callee(
        spec.function.name,
        spec.signature,
        result,
        precondition,
        names,
        spec.overflow,
        records,
        proof.host_terms,
    )


def needed_schema(schema: Records, terms: tuple[Term, ...]) -> Records:
    """Keep the declarations referenced by a callee and their field types."""
    formulas = [
        formula
        for term in terms
        for formula in (term.smt, *(check.formula for check in term.checks))
    ]
    symbols = {
        symbol for formula in formulas for symbol in re.findall(r"[A-Za-z_][A-Za-z_0-9]*", formula)
    }
    kinds = {payload_type(term.sort) or term.sort for term in terms}
    selected = set()
    for kind, definition in reversed(tuple(ordered_records(schema).items())):
        smt = smt_sort(kind)
        owned = {smt, smt_sort(OptionalType(kind)), f"none_{smt}", f"some_{smt}", f"value_{smt}"}
        if isinstance(definition, Record):
            owned.update(
                {definition.constructor, *(definition.accessor(name) for name in definition.fields)}
            )
        else:
            variants = {definition.symbol(member) for member in definition.members}
            owned.update(variants | {f"payload_{variant}" for variant in variants})
        if kind in kinds or not owned.isdisjoint(symbols):
            selected.add(kind)
            kinds.update(shape_dependencies(definition))
    return {kind: definition for kind, definition in schema.items() if kind in selected}
