"""Refine local bindings along Python Boolean guard paths."""

import ast

from .logic import Term, literal, present
from .value_types import payload_type

MODELED_RAISES = frozenset(
    {"ValueError", "ZeroDivisionError", "KeyError", "RuntimeError", "OverflowError", "IndexError"}
)


def modeled_raise_name(statement: ast.Raise, shadowed: set[str]) -> str | None:
    if statement.cause is not None or statement.exc is None:
        return None
    match statement.exc:
        case ast.Name(id=name) if name in MODELED_RAISES and name not in shadowed:
            return name
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if (
            name in MODELED_RAISES
            and name not in shadowed
            and len(args) <= 1
            and all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in args)
        ):
            return name
    return None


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
                and payload_type(names[target.id].sort) is not None
            ):
                absent = {**names, target.id: literal(None)}
                active = {**names, target.id: present(names[target.id])}
                return (absent, active) if isinstance(op, ast.Is) else (active, absent)
        case ast.UnaryOp(op=ast.Not(), operand=value):
            yes, no = narrowed(value, names)
            return no, yes
        case ast.BoolOp(op=op, values=values):
            # Only a true conjunction or a false disjunction determines every operand.
            conjunction = isinstance(op, ast.And)
            branch = names
            for value in values:
                yes, no = narrowed(value, branch)
                branch = yes if conjunction else no
            return (branch, names) if conjunction else (names, branch)
    return names, names
