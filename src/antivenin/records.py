"""Frozen Python dataclasses as immutable Core records."""

import ast
import re
from dataclasses import dataclass, field
from inspect import Parameter, Signature

from .arithmetic import at_boundary
from .errors import VerificationError
from .logic import (
    Term,
    binary,
    conjunction,
    is_none,
    literal,
    optional_declaration,
    present,
    require,
    smt_sort,
    unary,
)
from .safety import Requirement, under
from .signature import scalar_annotation
from .value_types import EnumValue, NamedType, OptionalType, RecordValue, Sort, Value, payload_type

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


def shape_dependencies(definition: Record | Enumeration | VariantUnion) -> tuple[NamedType, ...]:
    if isinstance(definition, VariantUnion):
        return definition.variants
    if isinstance(definition, Record):
        return tuple(
            kind
            for field in definition.fields.values()
            if isinstance(kind := payload_type(field) or field, NamedType)
        )
    return ()


def ordered_records(records: Records) -> Records:
    ordered: Records = {}

    def visit(kind: NamedType) -> None:
        if kind in ordered:
            return
        if kind not in records:
            raise VerificationError(
                f"Import the linked record type {kind.name!r}.", stage="dependencies"
            )
        definition = records[kind]
        for required in shape_dependencies(definition):
            visit(required)
        ordered[kind] = definition

    for kind in records:
        visit(kind)
    return ordered


def named_declarations(records: Records) -> str:
    return "".join(
        definition.declaration() + optional_declaration(definition.kind)
        for definition in ordered_records(records).values()
    )


def field_access(records: Records, term: Term, name: str, line: int) -> Term:
    record = records.get(term.sort)
    if not isinstance(record, Record):
        raise VerificationError("Field access requires a declared record.", line=line)
    return record.select(term, name, line)


def compare(
    records: Records, operator: str, left: Term, right: Term, line: int, *, native: bool = False
) -> Term:
    if operator not in {"==", "!="}:
        return binary(operator, left, right, line)
    if not any(isinstance(kind, (NamedType, OptionalType)) for kind in (left.sort, right.sort)):
        return binary(operator, left, right, line)
    same = record_equality(records, left, right, line, native=native)
    return unary("not", same) if operator == "!=" else same


def record_equality(records: Records, left: Term, right: Term, line: int, *, native: bool) -> Term:
    if isinstance(right.sort, OptionalType):
        left, right = right, left
    if isinstance(left.sort, OptionalType):
        if right.sort not in {left.sort, left.sort.payload, type(None)}:
            return Term(bool, "false", left.checks + right.checks)
        right = require(right, left.sort, line)
        return optional_record_equality(records, left, right, line, native=native)
    left, right = align_variants(records, left, right)
    if left.sort != right.sort:
        return Term(bool, "false", left.checks + right.checks)
    definition = records[left.sort]
    if isinstance(definition, Record):
        terms = [
            field_equality(
                records,
                definition.select(left, name),
                definition.select(right, name),
                line,
                native=native,
            )
            for name in definition.fields
        ]
        equal = conjunction(terms)
        return Term(bool, equal.smt, left.checks + right.checks + equal.checks)
    if isinstance(definition, VariantUnion):
        return union_equality(records, definition, left, right, line, native=native)
    return Term(bool, f"(= {left.smt} {right.smt})", left.checks + right.checks)


def align_variants(records: Records, left: Term, right: Term) -> tuple[Term, Term]:
    if isinstance(definition := records.get(left.sort), VariantUnion):
        right = definition.wrap(right)
    if isinstance(definition := records.get(right.sort), VariantUnion):
        left = definition.wrap(left)
    return left, right


def field_equality(records: Records, left: Term, right: Term, line: int, *, native: bool) -> Term:
    equal = compare(records, "==", left, right, line, native=native)
    if native and left.sort is float:
        valid = f"(and (not (fp.isNaN {left.smt})) (not (fp.isNaN {right.smt})))"
        check = Requirement(valid, "Native record equality requires non-NaN fields.", line)
        return Term(bool, equal.smt, (*equal.checks, check))
    if native and left.sort == float | None:
        checks = tuple(
            Requirement(
                f"(or {is_none(value).smt} (not (fp.isNaN {present(value).smt})))",
                "Native record equality requires non-NaN fields.",
                line,
            )
            for value in (left, right)
        )
        return Term(bool, equal.smt, equal.checks + checks)
    return equal


def optional_record_equality(records, left, right, line, *, native):
    l_none, r_none = is_none(left).smt, is_none(right).smt
    payload = record_equality(
        records,
        present(left.without_checks()),
        present(right.without_checks()),
        line,
        native=native,
    )
    both = f"(and (not {l_none}) (not {r_none}))"
    checks = (*left.checks, *right.checks, *under(payload.checks, both))
    return Term(bool, f"(ite {l_none} {r_none} (and (not {r_none}) {payload.smt}))", checks)


def union_equality(records, definition, left, right, line, *, native):
    cases, checks = [], [*left.checks, *right.checks]
    for kind in definition.variants:
        test = f"(and {definition.is_variant(left, kind.name).smt} {definition.is_variant(right, kind.name).smt})"
        equal = record_equality(
            records,
            definition.payload(left.without_checks(), kind),
            definition.payload(right.without_checks(), kind),
            line,
            native=native,
        )
        cases.append(f"(and {test} {equal.smt})")
        checks.extend(under(equal.checks, test))
    return Term(bool, "(or " + " ".join(cases) + ")", tuple(checks))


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
            check_method_names(statement)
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


def check_method_names(method: ast.FunctionDef) -> None:
    for node in ast.walk(method):
        match node:
            case ast.Name(id=name) | ast.arg(arg=name) | ast.Attribute(attr=name):
                if name == "__class__" or (name.startswith("__") and not name.endswith("__")):
                    raise VerificationError(
                        "Implicit class and name-mangled references are unsupported in record methods.",
                        stage="capabilities",
                        line=node.lineno,
                    )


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
