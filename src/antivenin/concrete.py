"""Evaluate values in executable Core properties without executing spec text."""

from dataclasses import dataclass, field
from types import NoneType

from .errors import VerificationError
from .integer_smt import UNBOUNDED_BIT_OPERATIONS
from .logic import DATATYPES, Term, byte_literal, conjunction, literal, require, smt_sort
from .proof import query
from .records import Enumeration, Records, VariantUnion, as_python, from_python, named_declarations
from .safety import Requirement
from .signature import ports_for
from .smt_model import decode_value, expressions, read_values
from .value_types import BUFFER, EnumValue, NamedType, RecordValue, Sort, Value, payload_type
from .virtual_host import VirtualHost


def typed_literal(value: Value, kind: Sort, records: Records) -> Term:
    if (payload := payload_type(kind)) is not None:
        return require(
            literal(None) if value is None else typed_literal(value, payload, records), kind
        )
    if isinstance(value, EnumValue):
        return records[value.kind].member(value.member, 1)
    if isinstance(value, RecordValue):
        record = records[value.kind]
        term = record.term(
            [typed_literal(item, record.fields[name], records) for name, item in value.fields]
        )
        definition = records.get(kind)
        return definition.wrap(term) if isinstance(definition, VariantUnion) else term
    return require(literal(value), kind)


def empty_value(kind: Sort, records: Records) -> Value:
    if isinstance(kind, NamedType):
        definition = records[kind]
        if isinstance(definition, Enumeration):
            return EnumValue(kind, definition.members[0])
        if isinstance(definition, VariantUnion):
            return empty_value(definition.variants[0], records)
        return RecordValue(
            kind,
            tuple((name, empty_value(field, records)) for name, field in definition.fields.items()),
        )
    if payload_type(kind) is not None or kind is NoneType:
        return None
    return {bytes: b"", str: "", bool: False, float: 0.0, BUFFER: []}.get(kind, 0)


def solver_definitions(records: Records) -> str:
    return DATATYPES + UNBOUNDED_BIT_OPERATIONS + named_declarations(records)


def bind_arguments(spec, args: list[Term], line: int, allow_ports: bool) -> list[Term]:
    ports = ports_for(spec.signature)
    if ports and not allow_ports:
        raise VerificationError("This property requires a pure function.", stage="parse", line=line)
    try:
        supplied = spec.signature.bind(*args, **ports)
    except TypeError as error:
        raise VerificationError(
            f"Invalid property call: {error}", stage="parse", line=line
        ) from error
    terms = []
    for name in supplied.arguments.keys() - ports.keys():
        term = supplied.arguments[name]
        kind = spec.signature.parameters[name].annotation
        typed = byte_literal(term, kind, line)
        require(typed, kind, line)
        terms.append((name, typed))
    converted = dict(terms)
    return [converted[name] for name in supplied.arguments if name in converted]


@dataclass
class ConcreteCalls:
    functions: dict
    records: Records
    namespace: dict | None = None
    z3: str = "z3"
    host: VirtualHost | None = None
    allow_ports: bool = False
    observations: list[Value] = field(default_factory=list)
    output: list[bytes] = field(default_factory=list)

    def __call__(self, name: str, args: list[Term], line: int, active: bool = True) -> Term:
        spec = self.functions.get(name)
        if spec is None:
            raise VerificationError(
                f"Unknown property function {name!r}.", stage="parse", line=line
            )
        args = bind_arguments(spec, args, line, self.allow_ports)
        returns = spec.signature.return_annotation
        if self.namespace is None:
            return literal(None) if returns is NoneType else Term(returns, "property_result")
        if not active:
            return typed_literal(empty_value(returns, self.records), returns, self.records)
        values = self.evaluate(args)
        if values is not None:
            try:
                result = self.invoke(spec, name, values)
                return typed_literal(result, returns, self.records)
            except (ArithmeticError, ValueError, TypeError):
                pass
        term = typed_literal(empty_value(returns, self.records), returns, self.records)
        return Term(
            term.sort, term.smt, (*term.checks, Requirement("false", "Property call failed.", line))
        )

    def invoke(self, spec, name: str, values: list[Value]) -> Value:
        ports = {}
        if self.host is not None:
            self.host.stdout = b""
            ports = {
                key: getattr(self.host, port.parameter)
                for key, port in ports_for(spec.signature).items()
            }
        result = self.namespace[name](
            *(as_python(value, self.namespace) for value in values), **ports
        )
        value = from_python(result, self.records, self.namespace)
        self.observations.append(value)
        if self.host is not None:
            self.output.append(self.host.stdout)
        return value

    def truth(self, term: Term) -> bool | None:
        result = self.evaluate([term])
        return result[0] if result is not None else None

    def evaluate(self, arguments: list[Term]) -> list[Value] | None:
        try:
            if not any(term.checks for term in arguments):
                return [
                    None
                    if term.sort is NoneType
                    else decode_value(expressions(term.smt)[0], term.sort, self.records)
                    for term in arguments
                ]
        except (IndexError, ValueError, TypeError, KeyError, StopIteration):
            pass
        symbols = {
            f"value{i}": term for i, term in enumerate(arguments) if term.sort is not NoneType
        }
        safe = conjunction(
            [Term(bool, check.formula) for term in arguments for check in term.checks]
        )
        definitions = "".join(
            f"(define-fun {name} () {smt_sort(term.sort)} {term.smt})\n"
            for name, term in symbols.items()
        )
        names = " ".join(symbols)
        output = query(
            self.z3,
            f"(set-logic ALL)\n{solver_definitions(self.records)}{definitions}"
            f"(define-fun valid () Bool {safe.smt})\n(check-sat)\n(get-value (valid {names}))\n",
        )
        values = read_values(output, {"valid", *symbols})
        if values["valid"] == "false":
            return None
        return [
            None
            if term.sort is NoneType
            else decode_value(values[f"value{i}"], term.sort, self.records)
            for i, term in enumerate(arguments)
        ]
