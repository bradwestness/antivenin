"""Validate Python source and lower its closed function subset."""

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import Signature
from typing import TypeVar

from .arithmetic import at_boundary, negative, operate
from .errors import VerificationError
from .indexed import indexed
from .invariants import RecordModel
from .logic import (
    Term,
    binary,
    buffer_term,
    conditional,
    conjunction,
    is_none,
    literal,
    require,
    sequence_call,
    unary,
)
from .modular import Callee
from .native_integers import lower_from_bytes
from .native_sequences import METHODS, lower_method
from .ports import lower_port_call
from .python_module import without_docstring
from .records import Enumeration, Record, Records, VariantUnion, compare, field_access
from .safety import Requirement, under
from .signature import ports_for
from .source_guards import modeled_raise_name, narrowed, none_test
from .value_types import SCALARS, NamedType, OptionalType, Port, accepts

ARITHMETIC = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.FloorDiv: "//",
    ast.Div: "true_divide",
    ast.Mod: "%",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
}
COMPARISON = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
MAX_PATHS = 256
MAX_HELPER_CALLS = 256
T = TypeVar("T")


def call_arguments(
    node: ast.Call, evaluate: Callable[[ast.expr], T]
) -> tuple[list[T], dict[str, T]]:
    if any(isinstance(arg, ast.Starred) for arg in node.args):
        raise VerificationError("Starred call arguments are unsupported.", line=node.lineno)
    positional = [evaluate(arg) for arg in node.args]
    named = {}
    for kwarg in node.keywords:
        if kwarg.arg is None or kwarg.arg in named:
            raise VerificationError(
                "Unpacked or duplicate keyword arguments are unsupported.", line=node.lineno
            )
        named[kwarg.arg] = evaluate(kwarg.value)
    return positional, named


def atom(node: ast.expr, names: dict[str, Term]) -> Term:
    if isinstance(node, ast.Constant) and (
        node.value is None or type(node.value) in SCALARS.values()
    ):
        return literal(node.value)
    if isinstance(node, ast.Name):
        if node.id in names:
            return names[node.id]
        raise VerificationError(f"Unbound local name {node.id!r}.", line=node.lineno)
    raise VerificationError(
        f"Unsupported Python expression {type(node).__name__}.",
        stage="capabilities",
        line=node.lineno,
    )


@dataclass(frozen=True)
class Function:
    node: ast.FunctionDef
    signature: Signature

    @property
    def ports(self) -> dict[str, Port]:
        return ports_for(self.signature)


@dataclass(frozen=True)
class PathState:
    names: dict[str, Term]
    guards: tuple[Term, ...] = ()


@dataclass(frozen=True)
class ReturnPath:
    guards: tuple[Term, ...]
    value: Term


@dataclass
class Helpers:
    functions: dict[str, Function]
    overflow: str = "unbounded"
    model: RecordModel | None = None
    imports: dict[str, dict[str, Callee]] = field(default_factory=dict)
    uses: int = field(default=0, init=False)
    host_terms: dict[str, Term] = field(default_factory=dict, init=False)
    assumptions: list[Term] = field(default_factory=list, init=False)

    @property
    def records(self) -> Records:
        return {} if self.model is None else self.model.records

    def boundary(self, term: Term, kind, line: int) -> Term:
        definition = self.records.get(kind)
        if isinstance(definition, VariantUnion):
            term = definition.wrap(term)
        return at_boundary(term, kind, self.overflow, line)

    def inline(
        self,
        name: str,
        args: list[Term],
        kwargs: dict[str, Term],
        active: tuple[str, ...],
        line: int,
    ) -> Term:
        if name in active:
            raise VerificationError(
                f"Recursive helper call to {name!r}.", stage="capabilities", line=line
            )
        self.uses += 1
        if self.uses > MAX_HELPER_CALLS:
            raise VerificationError("Function exceeds the 256-call inlining limit.", line=line)
        function = self.functions[name]
        try:
            bound = function.signature.bind(*args, **kwargs)
        except TypeError as error:
            raise VerificationError(f"Invalid call to {name!r}: {error}", line=line) from error
        names = {}
        checks = [check for term in (*args, *kwargs.values()) for check in term.checks]
        for param in function.signature.parameters.values():
            actual = (
                bound.arguments[param.name]
                if param.name in bound.arguments
                else literal(param.default)
            )
            if isinstance(param.annotation, Port):
                if actual.sort is not param.annotation:
                    raise VerificationError(
                        f"Call to {name!r} requires the matching {param.name!r} port.",
                        stage="capabilities",
                        line=line,
                    )
                continue
            value = self.boundary(actual.without_checks(), param.annotation, line)
            checks.extend(value.checks)
            if self.model is not None and isinstance(value.sort, (NamedType, OptionalType)):
                checks.extend(self.model.constraints(value, line))
            names[param.name] = value.without_checks()
        body = Body(function, self, (*active, name))
        paths = body.lower(names)
        if not paths:
            raise VerificationError(
                f"Helper {name!r} has no returning path.", stage="capabilities", line=line
            )
        result = paths[-1].value
        for path in reversed(paths[:-1]):
            result = conditional(conjunction(list(path.guards)), path.value, result, line)
        return Term(
            result.sort, result.smt, (*checks, *body.checks, *body.raise_checks, *result.checks)
        )


class Body:
    def __init__(
        self, function: Function, helpers: Helpers, active: tuple[str, ...], *, native=False
    ):
        self.function = function
        self.helpers = helpers
        self.active = active
        self.native = native
        self.returns: list[ReturnPath] = []
        self.checks: list[Requirement] = []
        self.raise_checks: list[Requirement] = []
        self.assignments = {
            node.id
            for node in ast.walk(function.node)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        }
        self.ports = function.ports
        if reassigned := self.assignments.intersection(self.ports):
            raise VerificationError(
                f"Cannot rebind capability ports {sorted(reassigned)}.", stage="capabilities"
            )
        self.locals = self.assignments | function.signature.parameters.keys()

    def lower(self, names: dict[str, Term]) -> list[ReturnPath]:
        node = self.function.node
        if model := self.helpers.model:
            names = {
                **{
                    key: literal(value)
                    for key, value in model.source_constants.items()
                    if key not in self.locals
                },
                **names,
            }
        states = self.block(without_docstring(node.body), [PathState(names)])
        if states:
            kind = self.function.signature.return_annotation
            if not accepts(kind, None):
                raise VerificationError("Every code path must return a value.", line=node.lineno)
            self.returns.extend(
                ReturnPath(state.guards, require(literal(None), kind)) for state in states
            )
        return self.returns

    def block(self, statements: list[ast.stmt], states: list[PathState]) -> list[PathState]:
        for statement in statements:
            if not states:
                raise VerificationError(
                    "Unreachable statement in a verified function.", line=statement.lineno
                )
            states = [item for state in states for item in self.step(statement, state)]
            if len(states) + len(self.returns) > MAX_PATHS:
                raise VerificationError(
                    "Function exceeds the verifier's 256-path limit.", line=statement.lineno
                )
        return states

    def step(self, statement: ast.stmt, state: PathState) -> list[PathState]:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                term = self.observe(self.expression(value, state.names), state)
                updated = {**state.names, name: term}
                return [PathState(updated, state.guards)]
            case ast.If(test=test, body=yes, orelse=no):
                condition = self.observe(
                    require(self.expression(test, state.names), bool, test.lineno), state
                )
                yes_names, no_names = narrowed(test, state.names)
                positive = PathState(yes_names, (*state.guards, condition))
                negative = PathState(no_names, (*state.guards, unary("not", condition)))
                return self.block(yes, [positive]) + self.block(no, [negative])
            case ast.Return(value=value):
                term = literal(None) if value is None else self.expression(value, state.names)
                term = self.helpers.boundary(
                    term, self.function.signature.return_annotation, statement.lineno
                )
                term = self.observe(term, state)
                self.returns.append(ReturnPath(state.guards, term))
                return []
            case ast.Expr(value=ast.Call() as call):
                self.observe(self.call(call, state.names), state)
                return [state]
            case ast.Assert(test=test, msg=None) if self.native:
                self.observe(require(self.expression(test, state.names), bool, test.lineno), state)
                return [state]
            case ast.Pass():
                return [state]
            case ast.Raise() as raised if exc := modeled_raise_name(raised, set(state.names)):
                guard = conjunction(list(state.guards)).smt
                req = Requirement("false", f"Function may raise {exc}.", statement.lineno)
                self.raise_checks.extend(under([req], guard))
                return []
            case _:
                raise VerificationError(
                    f"Unsupported Python statement {type(statement).__name__}.",
                    stage="capabilities",
                    line=statement.lineno,
                )

    def observe(self, term: Term, state: PathState) -> Term:
        if term.checks:
            self.checks.extend(under(term.checks, conjunction(list(state.guards)).smt))
            return term.without_checks()
        return term

    def expression(self, node: ast.expr, names: dict[str, Term]) -> Term:
        if isinstance(node, ast.Call):
            return self.call(node, names)
        match node:
            case ast.UnaryOp(op=ast.Not(), operand=value):
                return unary("not", self.expression(value, names), node.lineno)
            case ast.UnaryOp(op=ast.USub(), operand=value):
                return negative(self.expression(value, names), self.helpers.overflow, node.lineno)
            case ast.UnaryOp(op=ast.Invert(), operand=value):
                return operate(
                    "-",
                    literal(-1),
                    self.expression(value, names),
                    self.helpers.overflow,
                    node.lineno,
                )
            case ast.BinOp(op=operator, left=left, right=right) if type(operator) in ARITHMETIC:
                return operate(
                    ARITHMETIC[type(operator)],
                    self.expression(left, names),
                    self.expression(right, names),
                    self.helpers.overflow,
                    node.lineno,
                )
            case ast.BoolOp(op=operator, values=values):
                return self.boolean_chain(
                    "and" if isinstance(operator, ast.And) else "or", values, names
                )
            case ast.Compare():
                return self.comparison(node, names)
            case ast.IfExp(test=test, body=yes, orelse=no):
                yes_names, no_names = narrowed(test, names)
                return conditional(
                    self.expression(test, names),
                    self.expression(yes, yes_names),
                    self.expression(no, no_names),
                    node.lineno,
                )
            case _:
                return self.collection_expression(node, names)

    def collection_expression(self, node: ast.expr, names: dict[str, Term]) -> Term:
        match node:
            case ast.Attribute(value=value, attr=name):
                return self.attribute(value, name, names, node.lineno)
            case ast.List(elts=elements):
                return buffer_term([self.expression(element, names) for element in elements])
            case ast.Subscript(value=value, slice=index):
                return indexed(
                    self.expression(value, names),
                    self.expression(index, names),
                    node.lineno,
                    native=True,
                )
            case _:
                return atom(node, names)

    def boolean_chain(self, operator: str, values: list[ast.expr], names: dict[str, Term]) -> Term:
        left = self.expression(values[0], names)
        for previous, value in zip(values[:-1], values[1:], strict=True):
            yes, no = narrowed(previous, names)
            names = yes if operator == "and" else no
            left = binary(operator, left, self.expression(value, names), value.lineno)
        return left

    def comparison(self, node: ast.Compare, names: dict[str, Term]) -> Term:
        match node:
            case ast.Compare(left=left, ops=[(ast.Is() | ast.IsNot()) as op], comparators=[right]):
                target = none_test(left, right)
                if target is not None:
                    term = is_none(self.expression(target, names))
                    return unary("not", term) if isinstance(op, ast.IsNot) else term
            case ast.Compare(left=left, ops=[(ast.In() | ast.NotIn()) as op], comparators=[right]):
                term = sequence_call(
                    "contains",
                    [self.expression(right, names), self.expression(left, names)],
                    node.lineno,
                )
                return unary("not", term) if isinstance(op, ast.NotIn) else term
        left = self.expression(node.left, names)
        comparisons = []
        for operator, right_expr in zip(node.ops, node.comparators, strict=True):
            if type(operator) not in COMPARISON:
                raise VerificationError(
                    f"Unsupported Python comparison {type(operator).__name__}.", line=node.lineno
                )
            right = self.expression(right_expr, names)
            comparisons.append(
                compare(
                    self.helpers.records,
                    COMPARISON[type(operator)],
                    left,
                    right,
                    node.lineno,
                    native=True,
                )
            )
            left = right
        return conjunction(comparisons)

    def call(self, node: ast.Call, names: dict[str, Term]) -> Term:
        if isinstance(node.func, ast.Attribute):
            return self.attribute_call(node, names)
        if not isinstance(node.func, ast.Name):
            raise VerificationError(
                "Expected a direct call to a private helper or capability port.",
                stage="capabilities",
                line=node.lineno,
            )
        name = node.func.id
        helper = name in self.helpers.functions and name not in self.locals
        args, kwargs = call_arguments(
            node,
            lambda value: (
                self.linked_argument(value, names) if helper else self.expression(value, names)
            ),
        )
        if name == "len" and name not in self.locals and not kwargs:
            return sequence_call(name, args, node.lineno)
        if name in self.ports:
            return lower_port_call(
                self.ports[name],
                args,
                kwargs,
                node.lineno,
                self.helpers.overflow,
                self.helpers.host_terms,
            )
        if helper:
            return self.helpers.inline(name, args, kwargs, self.active, node.lineno)
        if (
            isinstance(record := self.helpers.records.get(NamedType(name)), Record)
            and name not in self.locals
        ):
            return record.construct(args, kwargs, self.helpers.overflow, node.lineno)
        raise VerificationError(
            f"Call to {name!r} is not a private helper or capability port.",
            stage="capabilities",
            line=node.lineno,
        )

    def linked_argument(self, node: ast.expr, names: dict[str, Term]) -> Term:
        if isinstance(node, ast.Name) and node.id in self.ports:
            return Term(self.ports[node.id], "")
        return self.expression(node, names)

    def attribute_call(self, node: ast.Call, names: dict[str, Term]) -> Term:
        attr = node.func
        assert isinstance(attr, ast.Attribute)
        if isinstance(attr.value, ast.Name) and attr.value.id not in self.locals:
            if attr.value.id == "int" and attr.attr == "from_bytes":
                return lower_from_bytes(
                    node, lambda value: self.expression(value, names), self.helpers.overflow
                )
            exports = self.helpers.imports.get(attr.value.id)
            if exports is not None:
                if attr.attr not in exports:
                    raise VerificationError(
                        f"Unverified dependency export {attr.value.id}.{attr.attr}.",
                        stage="dependencies",
                        line=node.lineno,
                    )
                args, kwargs = call_arguments(
                    node, lambda value: self.linked_argument(value, names)
                )
                export = exports[attr.attr]
                export.in_schema(self.helpers.records, node.lineno)
                return export.apply(
                    args, kwargs, self.helpers.host_terms, node.lineno, self.helpers.assumptions
                )
        receiver = self.expression(attr.value, names)
        if isinstance(receiver.sort, NamedType):
            if member := self.member_call(node, receiver, names):
                return member
        if attr.attr in METHODS:
            args, kwargs = call_arguments(node, lambda value: self.expression(value, names))
            return lower_method(attr.attr, receiver, args, kwargs, node.lineno)
        raise VerificationError(
            "Unsupported Python method call.", stage="capabilities", line=node.lineno
        )

    def member_call(self, node: ast.Call, receiver: Term, names: dict[str, Term]) -> Term | None:
        method = f"{receiver.sort.name}.{node.func.attr}"
        if method in self.helpers.functions:
            args, kwargs = call_arguments(node, lambda value: self.linked_argument(value, names))
            return self.helpers.inline(method, [receiver, *args], kwargs, self.active, node.lineno)
        linked = [exports[method] for exports in self.helpers.imports.values() if method in exports]
        if not linked:
            return None
        if len(linked) > 1:
            raise VerificationError(
                "The receiver method has ambiguous bindings.",
                stage="dependencies",
                line=node.lineno,
            )
        callee = linked[0]
        callee.in_schema(self.helpers.records, node.lineno)
        args, kwargs = call_arguments(node, lambda value: self.linked_argument(value, names))
        return callee.apply(
            [receiver, *args],
            kwargs,
            self.helpers.host_terms,
            node.lineno,
            self.helpers.assumptions,
        )

    def attribute(self, value: ast.expr, name: str, names: dict[str, Term], line: int) -> Term:
        if isinstance(value, ast.Name) and value.id not in self.locals:
            definition = self.helpers.records.get(NamedType(value.id))
            if isinstance(definition, Enumeration):
                return definition.member(name, line)
        return field_access(self.helpers.records, self.expression(value, names), name, line)
