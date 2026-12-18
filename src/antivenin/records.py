"""Frozen Python dataclasses as immutable Core records."""

import ast
import re
from dataclasses import dataclass, field
from inspect import Parameter, Signature

from .arithmetic import at_boundary
from .errors import VerificationError
from .logic import Term, binary, is_none, literal, optional_declaration, present, smt_sort
from .safety import Requirement
from .signature import scalar_annotation
from .value_types import EnumValue, NamedType, RecordValue, Sort, Value, payload_type

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


@dataclass(frozen=True)
class Record:
    kind: NamedType
    fields: dict[str, Sort]
    methods: dict[str, ast.FunctionDef] = field(default_factory=dict)

    @property
    def constructor(self) -> str:
        return f"make_{self.kind.name}"

    def accessor(self, name: str) -> str:
        return f"field_{len(self.kind.name)}_{self.kind.name}_{name}"

    def declaration(self) -> str:
        fields = "".join(
            f" ({self.accessor(name)} {smt_sort(kind)})" for name, kind in self.fields.items()
        )
        return f"(declare-datatype {smt_sort(self.kind)} (({self.constructor}{fields})))\n"

    def term(self, values: list[Term]) -> Term:
        arguments = " ".join(term.smt for term in values)
        smt = f"({self.constructor} {arguments})" if values else self.constructor
        return Term(self.kind, smt, tuple(check for term in values for check in term.checks))

    def construct(
        self, args: list[Term], kwargs: dict[str, Term], overflow: str, line: int
    ) -> Term:
        signature = Signature(
            Parameter(name, Parameter.POSITIONAL_OR_KEYWORD) for name in self.fields
        )
        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError as error:
            raise VerificationError(
                f"Invalid {self.kind.name} constructor: {error}", line=line
            ) from error
        return self.term(
            [
                at_boundary(bound.arguments[name], kind, overflow, line)
                for name, kind in self.fields.items()
            ]
        )

    def select(self, term: Term, name: str, line: int | None = None) -> Term:
        if name not in self.fields:
            raise VerificationError(f"{self.kind.name} has no field {name!r}.", line=line)
        return Term(self.fields[name], f"({self.accessor(name)} {term.smt})", term.checks)


@dataclass(frozen=True)
class Enumeration:
    kind: NamedType
    members: tuple[str, ...]

    def symbol(self, member: str) -> str:
        return f"member_{len(self.kind.name)}_{self.kind.name}_{member}"

    def declaration(self) -> str:
        members = " ".join(f"({self.symbol(member)})" for member in self.members)
        return f"(declare-datatype {smt_sort(self.kind)} ({members}))\n"

    def member(self, name: str, line: int) -> Term:
        if name not in self.members:
            raise VerificationError(f"{self.kind.name} has no variant {name!r}.", line=line)
        return Term(self.kind, self.symbol(name))

    def is_variant(self, term: Term, name: str, line: int) -> Term:
        member = self.member(name, line)
        return Term(bool, f"(= {term.smt} {member.smt})", term.checks)


@dataclass(frozen=True)
class VariantUnion:
    kind: NamedType
    variants: tuple[NamedType, ...]

    @property
    def members(self) -> tuple[str, ...]:
        return tuple(variant.name for variant in self.variants)

    def symbol(self, member: str) -> str:
        return f"variant_{len(self.kind.name)}_{self.kind.name}_{member}"

    def declaration(self) -> str:
        constructors = " ".join(
            f"({self.symbol(variant.name)} (payload_{self.symbol(variant.name)} {smt_sort(variant)}))"
            for variant in self.variants
        )
        return f"(declare-datatype {smt_sort(self.kind)} ({constructors}))\n"

    def wrap(self, term: Term) -> Term:
        if term.sort in self.variants:
            return Term(self.kind, f"({self.symbol(term.sort.name)} {term.smt})", term.checks)
        return term

    def is_variant(self, term: Term, name: str, line: int | None = None) -> Term:
        if name not in self.members:
            raise VerificationError(f"{self.kind.name} has no variant {name!r}.", line=line)
        return Term(bool, f"((_ is {self.symbol(name)}) {term.smt})", term.checks)

    def payload(self, term: Term, variant: NamedType) -> Term:
        return Term(variant, f"(payload_{self.symbol(variant.name)} {term.smt})", term.checks)


Records = dict[NamedType, Record | Enumeration | VariantUnion]


def named_declarations(records: Records) -> str:
    return "".join(
        definition.declaration() + optional_declaration(definition.kind)
        for definition in records.values()
    )


def field_access(records: Records, term: Term, name: str, line: int) -> Term:
    record = records.get(term.sort)
    if not isinstance(record, Record):
        raise VerificationError("Field access requires a declared record.", line=line)
    return record.select(term, name, line)


def compare(records: Records, operator: str, left: Term, right: Term, line: int) -> Term:
    if (
        operator in {"==", "!="}
        and left.sort == right.sort
        and isinstance(records.get(left.sort), Enumeration)
    ):
        equality = f"(= {left.smt} {right.smt})"
        return Term(
            bool, equality if operator == "==" else f"(not {equality})", left.checks + right.checks
        )
    return binary(operator, left, right, line)


def tag(records: Records, term: Term, line: int) -> Term:
    definition = records.get(term.sort)
    if not isinstance(definition, (Enumeration, VariantUnion)):
        raise VerificationError("tag() requires a declared enum or variant union.", line=line)
    members = definition.members
    result = literal(len(members) - 1)
    for index in range(len(members) - 2, -1, -1):
        predicate = definition.is_variant(term, members[index], line)
        result = Term(int, f"(ite {predicate.smt} {index} {result.smt})")
    return Term(int, result.smt, term.checks)


def unwrap(records: Records, term: Term, line: int) -> Term:
    if payload_type(term.sort) is not None:
        value = present(term)
        required = f"(not {is_none(term).smt})"
    elif isinstance(definition := records.get(term.sort), VariantUnion):
        variants = [
            variant for variant in definition.variants if variant.name in {"Ok", "Some", "Applied"}
        ]
        if len(variants) != 1:
            raise VerificationError("unwrap needs a unique success variant.", line=line)
        [variant] = variants
        required = definition.is_variant(term, variant.name, line).smt
        value = definition.payload(term, variant)
        record = records[variant]
        if len(record.fields) == 1:
            value = record.select(value, next(iter(record.fields)), line)
    else:
        raise VerificationError("unwrap requires an optional or success value.", line=line)
    return Term(
        value.sort,
        value.smt,
        (
            *value.checks,
            Requirement(required, "unwrap can inspect an absent or failed value.", line),
        ),
    )


def frozen_record(node: ast.ClassDef, records: Records) -> Record:
    match node.decorator_list:
        case [
            ast.Call(
                func=ast.Name(id="dataclass"),
                args=[],
                keywords=[ast.keyword(arg="frozen", value=ast.Constant(value=True))],
            )
        ] if not node.bases and not node.keywords and not getattr(node, "type_params", ()):
            pass
        case _:
            raise VerificationError(
                "Records must use @dataclass(frozen=True) without base classes.",
                stage="capabilities",
                line=node.lineno,
            )
    if not IDENTIFIER.fullmatch(node.name) or node.name.startswith("__"):
        raise VerificationError("Invalid record name.", line=node.lineno)
    fields = {}
    methods = {}
    for statement in node.body:
        if isinstance(statement, ast.FunctionDef):
            if (
                statement.name.startswith("__")
                or statement.decorator_list
                or getattr(statement, "type_params", ())
            ):
                raise VerificationError(
                    "Record methods must be plain instance methods.",
                    stage="capabilities",
                    line=statement.lineno,
                )
            if statement.name in fields or statement.name in methods:
                raise VerificationError(
                    f"Duplicate record member {statement.name!r}.", line=statement.lineno
                )
            methods[statement.name] = statement
            continue
        field = record_field(statement, records)
        if field is None:
            continue
        name, kind = field
        if name in fields or name in methods:
            raise VerificationError(f"Duplicate record field {name!r}.", line=statement.lineno)
        fields[name] = kind
    return Record(NamedType(node.name), fields, methods)


def record_field(statement: ast.stmt, records: Records) -> tuple[str, Sort] | None:
    match statement:
        case ast.Pass() | ast.Expr(value=ast.Constant(value=str())):
            return None
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=None) if (
            IDENTIFIER.fullmatch(name) and not name.startswith("__")
        ):
            kind = scalar_annotation(annotation)
            check_named_type(kind, records, statement.lineno)
            return name, kind
        case _:
            raise VerificationError(
                "Frozen record bodies allow annotated fields without defaults.",
                stage="capabilities",
                line=statement.lineno,
            )


def check_named_type(kind: Sort, records: Records, line: int) -> None:
    kind = payload_type(kind) or kind
    if isinstance(kind, NamedType) and kind not in records:
        raise VerificationError(f"Unknown named type {kind.name!r}.", line=line)


def enum_definition(node: ast.ClassDef) -> Enumeration:
    if node.decorator_list or node.keywords or getattr(node, "type_params", ()):
        raise VerificationError("Enum declarations must be plain classes.", line=node.lineno)
    members = {}
    for statement in node.body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
            if type(statement.value.value) is str:
                continue
        name, value = enum_member(statement)
        if name in members or value in members.values():
            raise VerificationError(
                "Enum aliases or duplicate members are unsupported.", line=statement.lineno
            )
        members[name] = value
    if not members:
        raise VerificationError("A verified Enum needs at least one member.", line=node.lineno)
    return Enumeration(NamedType(node.name), tuple(members))


def enum_member(statement: ast.stmt) -> tuple[str, int]:
    match statement:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=int(value))) if (
            type(value) is int
            and IDENTIFIER.fullmatch(name)
            and not name.startswith("_")
            and name != "mro"
        ):
            return name, value
    raise VerificationError(
        "Enum members require unique literal integer values.", line=statement.lineno
    )


def as_python(value: Value, namespace: dict):
    if isinstance(value, EnumValue):
        return namespace[value.kind.name][value.member]
    if isinstance(value, RecordValue):
        return namespace[value.kind.name](
            **{name: as_python(field, namespace) for name, field in value.fields}
        )
    return value


def from_python(value, records: Records, namespace: dict) -> Value:
    kind = NamedType(type(value).__name__)
    if kind in records and namespace.get(kind.name) is type(value):
        record = records[kind]
        if isinstance(record, Enumeration):
            return EnumValue(kind, value.name)
        return RecordValue(
            kind,
            tuple(
                (name, from_python(getattr(value, name), records, namespace))
                for name in record.fields
            ),
        )
    return value
