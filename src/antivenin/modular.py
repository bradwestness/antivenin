"""Instantiate a verified Python callee with caller arguments and a precondition."""

import re
from dataclasses import dataclass
from inspect import Signature
from types import NoneType

from .arithmetic import at_boundary, boundary_checks
from .contract import Expression
from .errors import VerificationError
from .invariants import RecordModel
from .logic import Term, binary, conditional, conjunction, literal, sequence_checks, smt_sort
from .records import Record, Records, VariantUnion, ordered_records, shape_dependencies
from .safety import Requirement, under
from .value_types import NamedType, OptionalType, Port, Value, payload_type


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
    assumptions: tuple[Term, ...] = ()

    def in_schema(self, records: Records, line: int) -> None:
        for kind, definition in self.records.items():
            if records.get(kind) is not definition:
                raise VerificationError(
                    f"Call to {self.name!r} needs the linked Python type {kind.name!r}.",
                    stage="dependencies",
                    line=line,
                )

    def apply(
        self,
        args: list[Term],
        kwargs: dict[str, Term],
        host_terms: dict[str, Term],
        line: int,
        assumptions: list[Term] | None = None,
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
        return self.instantiate_result(bindings, checks, line, assumptions)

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

    def instantiate_result(
        self,
        bindings: str,
        checks: tuple[Requirement, ...],
        line: int,
        assumptions: list[Term] | None = None,
    ) -> Term:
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
        all_checks = checks + tuple(conditions)
        if assumptions is not None and self.assumptions:
            guard = conjunction([Term(bool, check.formula) for check in all_checks]).smt
            for axiom in self.assumptions:
                instantiated = instantiate(axiom.smt, bindings)
                formula = instantiated if guard == "true" else f"(=> {guard} {instantiated})"
                assumptions.append(Term(bool, formula))
        smt = "" if self.result.sort is NoneType else instantiate(self.result.smt, bindings)
        return Term(self.result.sort, smt, all_checks)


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
    terms = (result, precondition, *names.values(), *proof.host_terms, *proof.assumptions)
    records = needed_schema(schema, terms)
    return Callee(
        spec.function.name,
        spec.signature,
        result,
        precondition,
        names,
        spec.overflow,
        records,
        proof.host_terms,
        proof.assumptions,
    )


def contract_model(
    spec,
    constants: dict[str, Value],
    records: RecordModel | None,
    *,
    signature: Signature | None = None,
    extra_precondition: Term | None = None,
) -> Callee:
    """Model a callee solely from its declared Given/Returns/When contracts."""
    sig = spec.signature if signature is None else signature
    names = _contract_parameters(sig)
    environment = {**{name: literal(value) for name, value in constants.items()}, **names}
    schema = records.records if records is not None else None
    given, entry_checks = _contract_preconditions(spec, environment, schema)
    domain_terms = _symbol_constraints(tuple(names.values()), spec.overflow, records)
    if extra_precondition is not None:
        domain_terms.append(extra_precondition)
    checks = entry_checks + tuple(
        check for term in names.values() for check in sequence_checks(term)
    )
    precondition = Term(bool, conjunction([*domain_terms, given]).smt, checks)
    ret_sort = sig.return_annotation
    result = literal(None) if ret_sort is NoneType else Term(ret_sort, "contract_result")
    host_terms = () if ret_sort is NoneType else (result,)
    assumptions = _contract_postconditions(spec, environment, result, records)
    needed = needed_schema(
        schema or {}, (result, precondition, *names.values(), *host_terms, *assumptions)
    )
    return Callee(
        spec.function.name,
        sig,
        result,
        precondition,
        names,
        spec.overflow,
        needed,
        host_terms,
        assumptions,
    )


def _contract_parameters(signature: Signature) -> dict[str, Term]:
    return {
        param.name: (
            literal(None) if param.annotation is NoneType else Term(param.annotation, f"arg{index}")
        )
        for index, param in enumerate(signature.parameters.values())
        if not isinstance(param.annotation, Port)
    }


def _contract_preconditions(
    spec, environment: dict[str, Term], schema: Records | None
) -> tuple[Term, tuple[Requirement, ...]]:
    given = []
    checks: list[Requirement] = []
    for clause in spec.function.contracts:
        if clause.kind == "given":
            term = Expression(
                clause.expression, environment, clause.line, spec.overflow, schema
            ).parse()
            checks.extend(under(term.checks, conjunction(given).smt))
            given.append(term.without_checks())
    return conjunction(given), tuple(checks)


def _symbol_constraints(
    symbols: tuple[Term, ...], overflow: str, records: RecordModel | None
) -> list[Term]:
    return [
        Term(bool, check.formula)
        for term in symbols
        if term.sort is not NoneType
        for check in (
            records.constraints(term)
            if records is not None and isinstance(term.sort, (NamedType, OptionalType))
            else (*boundary_checks(term, overflow), *sequence_checks(term))
        )
    ]


def _contract_postconditions(
    spec, environment: dict[str, Term], result: Term, records: RecordModel | None
) -> tuple[Term, ...]:
    schema = records.records if records is not None else None
    assumptions = _symbol_constraints((result,), spec.overflow, records)
    post_env = {**environment, "result": result}
    for clause in spec.function.contracts:
        if clause.kind == "given":
            continue
        post = Expression(
            clause.expression, post_env, clause.line, spec.overflow, schema, allow_old=True
        ).parse()
        if clause.condition:
            condition = Expression(
                clause.condition, environment, clause.line, spec.overflow, schema
            ).parse()
            guarantee = binary("=>", condition, post)
        else:
            guarantee = post
        assumptions.append(guarantee.without_checks())
    return tuple(assumptions)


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
