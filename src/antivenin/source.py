"""Validate and lower ordinary Python source without importing it."""

import ast
from dataclasses import dataclass
from types import CodeType

from .errors import VerificationError
from .logic import Term, binary, conditional, conjunction, literal, require, unary

ARITHMETIC = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}
COMPARISON = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
MAX_PATHS = 256


def module_functions(module: ast.Module) -> dict[str, ast.FunctionDef]:
    functions = {}
    for node in without_docstring(module.body):
        if not isinstance(node, ast.FunctionDef):
            raise VerificationError(
                "Verified modules allow a docstring and plain function definitions.",
                stage="capabilities",
                line=node.lineno,
            )
        if node.decorator_list or getattr(node, "type_params", ()):
            raise VerificationError(
                "Decorated or generic functions are outside the draft profile.",
                stage="capabilities",
                line=node.lineno,
            )
        if node.name in functions or node.name in {"int", "bool", "__builtins__"}:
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
        code = compile(module, file, "exec", dont_inherit=True)
    except SyntaxError as error:
        raise VerificationError(error.msg, line=error.lineno) from error
    return module_functions(module), code


def expression(node: ast.expr, names: dict[str, Term]) -> Term:
    match node:
        case ast.Constant(value=value) if type(value) in (int, bool):
            return literal(value)
        case ast.Name(id=name) if name in names:
            return names[name]
        case ast.Name(id=name):
            raise VerificationError(f"Unbound local name {name!r}.", line=node.lineno)
        case ast.UnaryOp(op=ast.Not(), operand=value):
            return unary("not", expression(value, names), node.lineno)
        case ast.UnaryOp(op=ast.USub(), operand=value):
            return unary("-", expression(value, names), node.lineno)
        case ast.BinOp(op=operator, left=left, right=right) if type(operator) in ARITHMETIC:
            return binary(
                ARITHMETIC[type(operator)],
                expression(left, names),
                expression(right, names),
                node.lineno,
            )
        case ast.BoolOp(op=operator, values=values):
            return boolean_chain("and" if isinstance(operator, ast.And) else "or", values, names)
        case ast.Compare():
            return comparison_chain(node, names)
        case ast.IfExp(test=test, body=yes, orelse=no):
            return conditional(
                expression(test, names), expression(yes, names), expression(no, names), node.lineno
            )
        case _:
            raise VerificationError(
                f"Unsupported Python expression {type(node).__name__}.",
                stage="capabilities",
                line=node.lineno,
            )


def boolean_chain(operator: str, values: list[ast.expr], names: dict[str, Term]) -> Term:
    left = expression(values[0], names)
    for value in values[1:]:
        left = binary(operator, left, expression(value, names), value.lineno)
    return left


def comparison_chain(node: ast.Compare, names: dict[str, Term]) -> Term:
    left = expression(node.left, names)
    comparisons = []
    for operator, right_expr in zip(node.ops, node.comparators, strict=True):
        if type(operator) not in COMPARISON:
            raise VerificationError(
                f"Unsupported Python comparison {type(operator).__name__}.", line=node.lineno
            )
        right = expression(right_expr, names)
        comparisons.append(binary(COMPARISON[type(operator)], left, right, node.lineno))
        left = right

    return conjunction(comparisons)


@dataclass(frozen=True)
class PathState:
    names: dict[str, Term]
    guards: tuple[Term, ...] = ()


@dataclass(frozen=True)
class ReturnPath:
    guards: tuple[Term, ...]
    value: Term


class Body:
    def __init__(self, return_type: type):
        self.return_type = return_type
        self.returns: list[ReturnPath] = []

    def lower(self, fn: ast.FunctionDef, names: dict[str, Term]) -> list[ReturnPath]:
        if self.block(without_docstring(fn.body), [PathState(names)]):
            raise VerificationError("Every code path must return a value.", line=fn.lineno)
        return self.returns

    def block(self, statements: list[ast.stmt], states: list[PathState]) -> list[PathState]:
        for statement in statements:
            if not states:
                raise VerificationError(
                    "Unreachable statement in a verified function.", line=statement.lineno
                )
            states = [next_state for state in states for next_state in self.step(statement, state)]
            if len(states) + len(self.returns) > MAX_PATHS:
                raise VerificationError(
                    "Function exceeds the draft's 256-path limit.", line=statement.lineno
                )
        return states

    def step(self, statement: ast.stmt, state: PathState) -> list[PathState]:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                updated = {**state.names, name: expression(value, state.names)}
                return [PathState(updated, state.guards)]
            case ast.If(test=test, body=yes, orelse=no):
                condition = require(expression(test, state.names), bool, test.lineno)
                positive = PathState(state.names, (*state.guards, condition))
                negative = PathState(state.names, (*state.guards, unary("not", condition)))
                return self.block(yes, [positive]) + self.block(no, [negative])
            case ast.Return(value=value) if value is not None:
                value = require(expression(value, state.names), self.return_type, statement.lineno)
                self.returns.append(ReturnPath(state.guards, value))
                return []
            case _:
                raise VerificationError(
                    f"Unsupported Python statement {type(statement).__name__}.",
                    stage="capabilities",
                    line=statement.lineno,
                )
