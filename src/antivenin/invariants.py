"""Apply record domains and Core invariants at function boundaries."""

from dataclasses import dataclass, field

from verifiedmark import SpecDocument, SpecInvariant

from .arithmetic import boundary_checks
from .contract import Expression
from .errors import VerificationError
from .logic import Term, is_none, literal, present, sequence_checks
from .records import Record, Records, VariantUnion
from .safety import Requirement, under
from .value_types import NamedType, OptionalType, Value


@dataclass(frozen=True)
class RecordModel:
    records: Records
    invariants: dict[NamedType, list[SpecInvariant]]
    constants: dict[str, Value]
    overflow: str
    inherited: tuple["RecordModel", ...] = ()
    source_constants: dict[str, Value] = field(default_factory=dict)

    def constraints(self, term: Term, line: int | None = None) -> list[Requirement]:
        checks = [*boundary_checks(term, self.overflow, line), *sequence_checks(term)]
        if isinstance(term.sort, OptionalType):
            return [
                *checks,
                *under(tuple(self.constraints(present(term), line)), f"(not {is_none(term).smt})"),
            ]
        definition = self.records.get(term.sort)
        if isinstance(definition, VariantUnion):
            for variant in definition.variants:
                case = definition.is_variant(term, variant.name).smt
                checks.extend(
                    under(tuple(self.constraints(definition.payload(term, variant), line)), case)
                )
        if not isinstance(definition, Record):
            return checks
        for parent in self.inherited:
            if parent.records.get(term.sort) is definition:
                checks.extend(parent.constraints(term, line))
        fields = self.fields(term)
        for value in fields.values():
            checks.extend(self.constraints(value, line))
        for invariant in self.invariants.get(term.sort, ()):
            predicate = self.parse(invariant, fields)
            checks.extend(predicate.checks)
            checks.append(
                Requirement(
                    predicate.smt,
                    f"Value can violate the {term.sort.name} invariant.",
                    line or invariant.line,
                )
            )
        return checks

    def fields(self, term: Term) -> dict[str, Term]:
        record = self.records[term.sort]
        return {name: record.select(term, name) for name in record.fields}

    def parse(self, invariant: SpecInvariant, fields: dict[str, Term]) -> Term:
        names = {**{name: literal(value) for name, value in self.constants.items()}, **fields}
        return Expression(
            invariant.expression, names, invariant.line, self.overflow, self.records
        ).parse()


def record_model(
    doc: SpecDocument,
    records: Records,
    constants: dict[str, Value],
    inherited: tuple[RecordModel, ...] = (),
    *,
    source_constants: dict[str, Value] | None = None,
) -> RecordModel:
    invariants: dict[NamedType, list[SpecInvariant]] = {}
    model = RecordModel(
        records, invariants, constants, doc.limits.overflow, inherited, source_constants or {}
    )
    for invariant in doc.invariants:
        kind = NamedType(invariant.type_name)
        if not isinstance(records.get(kind), Record) or not records[kind].fields:
            raise VerificationError(
                f"Invariant target {kind.name!r} must be a declared nonempty record.",
                line=invariant.line,
            )
        fields = model.fields(Term(kind, "invariant_probe"))
        model.parse(invariant, fields)
        invariants.setdefault(kind, []).append(invariant)
    return model
