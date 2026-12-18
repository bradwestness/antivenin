"""Validate Python source and lower its closed function subset."""

import ast
from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import Signature
from types import CodeType
from typing import TypeVar

from .errors import VerificationError
from .logic import (
    Term,
    binary,
    conditional,
    conjunction,
    is_none,
    literal,
    present,
    require,
    sequence_call,
    unary,
)
from .signature import ports_for
from .value_types import OPTIONALS, SCALARS, Port, accepts

ARITHMETIC = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}
COMPARISON = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
MAX_PATHS = 256
MAX_HELPER_CALLS = 256
T = TypeVar("T")


def callable_import(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.ImportFrom)
        and node.module == "collections.abc"
        and node.level == 0
        and len(node.names) == 1
        and node.names[0].name == "Callable"
        and node.names[0].asname is None
    )


def module_functions(body: list[ast.stmt]) -> dict[str, ast.FunctionDef]:
    functions = {}
    for node in body:
        if not isinstance(node, ast.FunctionDef):
            raise VerificationError(
                "Verified modules allow a docstring, the Callable import, and plain function definitions.",
                stage="capabilities",
                line=node.lineno,
            )
        if node.decorator_list or getattr(node, "type_params", ()):
            raise VerificationError(
                "Decorated or generic functions are outside the draft profile.",
                stage="capabilities",
                line=node.lineno,
            )
        if node.name in functions or node.name in {*SCALARS, "len", "Callable", "__builtins__"}:
            raise VerificationError(
                f"Duplicate or reserved definition {node.name!r}.", line=node.lineno
            )
        functions[node.name] = node
    return functions


def without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            return body[1:]
    return body


def parse_python(source: bytes, file: str) -> tuple[dict[str, ast.FunctionDef], CodeType]:
    try:
        module = ast.parse(source, filename=file)
        body = without_docstring(module.body)
        imported = bool(body and callable_import(body[0]))
        if imported:
            typing_import = body[0]
            body = body[1:]
            module.body.remove(typing_import)
        functions = module_functions(body)
        if not imported and any(
            isinstance(node, ast.Name) and node.id == "Callable"
            for fn in functions.values()
            for argument in fn.args.kwonlyargs
            if argument.annotation is not None
            for node in ast.walk(argument.annotation)
        ):
            raise VerificationError(
                "Capability ports require 'from collections.abc import Callable'."
            )
        code = compile(module, file, "exec", dont_inherit=True)
    except SyntaxError as error:
        raise VerificationError(error.msg, line=error.lineno) from error
    return functions, code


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


def none_test(left: ast.expr, right: ast.expr) -> ast.expr | None:
    if isinstance(right, ast.Constant) and right.value is None:
        return left
    if isinstance(left, ast.Constant) and left.value is None:
        return right
    return None


def narrowed(test: ast.expr, names: dict[str, Term]) -> tuple[dict[str, Term], dict[str, Term]]:
    match test:
        case ast.Compare(left=left, ops=[(ast.Is() | ast.IsNot()) as op], comparators=[right]):
            target = none_test(left, right)
            if (
                isinstance(target, ast.Name)
                and target.id in names
                and names[target.id].sort in OPTIONALS
            ):
                absent = {**names, target.id: literal(None)}
                active = {**names, target.id: present(names[target.id])}
                return (absent, active) if isinstance(op, ast.Is) else (active, absent)
    return names, names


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
    uses: int = field(default=0, init=False)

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
        for param in function.signature.parameters.values():
            actual = (
                bound.arguments[param.name]
                if param.name in bound.arguments
                else literal(param.default)
            )
            names[param.name] = require(actual, param.annotation, line)
        paths = Body(function, self, (*active, name)).lower(names)
        result = paths[-1].value
        for path in reversed(paths[:-1]):
            result = conditional(conjunction(list(path.guards)), path.value, result, line)
        return result


class Body:
    def __init__(
        self, function: Function, helpers: Helpers, active: tuple[str, ...], *, native=False
    ):
        self.function = function
        self.helpers = helpers
        self.active = active
        self.native = native
        self.returns: list[ReturnPath] = []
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
                    "Function exceeds the draft's 256-path limit.", line=statement.lineno
                )
        return states

    def step(self, statement: ast.stmt, state: PathState) -> list[PathState]:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                updated = {**state.names, name: self.expression(value, state.names)}
                return [PathState(updated, state.guards)]
            case ast.If(test=test, body=yes, orelse=no):
                condition = require(self.expression(test, state.names), bool, test.lineno)
                yes_names, no_names = narrowed(test, state.names)
                positive = PathState(yes_names, (*state.guards, condition))
                negative = PathState(no_names, (*state.guards, unary("not", condition)))
                return self.block(yes, [positive]) + self.block(no, [negative])
            case ast.Return(value=value):
                term = literal(None) if value is None else self.expression(value, state.names)
                term = require(term, self.function.signature.return_annotation, statement.lineno)
                self.returns.append(ReturnPath(state.guards, term))
                return []
            case ast.Expr(value=ast.Call() as call):
                self.call(call, state.names)
                return [state]
            case ast.Assert(test=test, msg=None) if self.native:
                require(self.expression(test, state.names), bool, test.lineno)
                return [state]
            case ast.Pass():
                return [state]
            case _:
                raise VerificationError(
                    f"Unsupported Python statement {type(statement).__name__}.",
                    stage="capabilities",
                    line=statement.lineno,
                )

    def expression(self, node: ast.expr, names: dict[str, Term]) -> Term:
        if isinstance(node, ast.Call):
            return self.call(node, names)
        match node:
            case ast.UnaryOp(op=ast.Not(), operand=value):
                return unary("not", self.expression(value, names), node.lineno)
            case ast.UnaryOp(op=ast.USub(), operand=value):
                return unary("-", self.expression(value, names), node.lineno)
            case ast.BinOp(op=operator, left=left, right=right) if type(operator) in ARITHMETIC:
                return binary(
                    ARITHMETIC[type(operator)],
                    self.expression(left, names),
                    self.expression(right, names),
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
                return atom(node, names)

    def boolean_chain(self, operator: str, values: list[ast.expr], names: dict[str, Term]) -> Term:
        left = self.expression(values[0], names)
        for value in values[1:]:
            left = binary(operator, left, self.expression(value, names), value.lineno)
        return left

    def comparison(self, node: ast.Compare, names: dict[str, Term]) -> Term:
        match node:
            case ast.Compare(left=left, ops=[(ast.Is() | ast.IsNot()) as op], comparators=[right]):
                target = none_test(left, right)
                if target is not None:
                    term = is_none(self.expression(target, names))
                    return unary("not", term) if isinstance(op, ast.IsNot) else term
        left = self.expression(node.left, names)
        comparisons = []
        for operator, right_expr in zip(node.ops, node.comparators, strict=True):
            if type(operator) not in COMPARISON:
                raise VerificationError(
                    f"Unsupported Python comparison {type(operator).__name__}.", line=node.lineno
                )
            right = self.expression(right_expr, names)
            comparisons.append(binary(COMPARISON[type(operator)], left, right, node.lineno))
            left = right
        return conjunction(comparisons)

    def call(self, node: ast.Call, names: dict[str, Term]) -> Term:
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"startswith", "endswith"}:
            return self.sequence_method(node, names)
        if not isinstance(node.func, ast.Name):
            raise VerificationError(
                "Expected a direct call to a private helper or capability port.",
                stage="capabilities",
                line=node.lineno,
            )
        name = node.func.id
        args, kwargs = call_arguments(node, lambda value: self.expression(value, names))
        if name == "len" and name not in self.locals and not kwargs:
            return sequence_call(name, args, node.lineno)
        if name in self.ports:
            return check_port_call(self.ports[name], args, kwargs, node.lineno)
        if name in self.helpers.functions and name not in self.locals:
            return self.helpers.inline(name, args, kwargs, self.active, node.lineno)
        raise VerificationError(
            f"Call to {name!r} is not a private helper or capability port.",
            stage="capabilities",
            line=node.lineno,
        )

    def sequence_method(self, node: ast.Call, names: dict[str, Term]) -> Term:
        attr = node.func
        assert isinstance(attr, ast.Attribute)
        if node.keywords or len(node.args) != 1:
            raise VerificationError(
                "Sequence predicates take a single positional argument.", line=node.lineno
            )
        operator = "starts_with" if attr.attr == "startswith" else "ends_with"
        args = [self.expression(attr.value, names), self.expression(node.args[0], names)]
        return sequence_call(operator, args, node.lineno)


def check_port_call(port: Port, args: list[Term], kwargs: dict[str, Term], line: int) -> Term:
    if kwargs or len(args) != len(port.inputs):
        raise VerificationError(f"Invalid call to capability port {port.parameter!r}.", line=line)
    for arg, kind in zip(args, port.inputs, strict=True):
        require(arg, kind, line)
    # Capability-bearing functions run scenarios and never send these terms to a solver.
    return Term(port.returns, f"capability_{port.parameter}_{line}")
