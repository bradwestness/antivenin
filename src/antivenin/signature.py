"""Python parameter kinds, annotations, and defaults shared by both inputs."""

import ast
from inspect import Parameter, Signature

from .errors import VerificationError

SCALARS = {"int": int, "bool": bool}


def annotation_type(node: ast.expr | None) -> type[int] | type[bool]:
    if isinstance(node, ast.Name) and node.id in SCALARS:
        return SCALARS[node.id]
    raise VerificationError(
        "Verified signatures require int or bool annotations.", line=getattr(node, "lineno", None)
    )


def scalar_literal(node: ast.expr) -> int | bool:
    match node:
        case ast.Constant(value=value) if type(value) in (int, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=value)) if type(value) is int:
            return -value
        case _:
            raise VerificationError("Expected an int or bool literal.", line=node.lineno)


def parameter(node: ast.arg, kind: int, default: ast.expr | None = None) -> Parameter:
    annotation = annotation_type(node.annotation)
    value = Parameter.empty if default is None else scalar_literal(default)
    if value is not Parameter.empty and type(value) is not annotation:
        raise VerificationError(
            f"Default for {node.arg!r} must have type {annotation.__name__}.", line=node.lineno
        )
    return Parameter(node.arg, kind, default=value, annotation=annotation)


def signature_of(fn: ast.FunctionDef) -> Signature:
    args = fn.args
    if args.vararg or args.kwarg:
        raise VerificationError(
            "Variadic parameters are outside the draft profile.", line=fn.lineno
        )
    positional = [
        *((arg, Parameter.POSITIONAL_ONLY) for arg in args.posonlyargs),
        *((arg, Parameter.POSITIONAL_OR_KEYWORD) for arg in args.args),
    ]
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    parameters = [
        parameter(arg, kind, default)
        for (arg, kind), default in zip(positional, defaults, strict=True)
    ]
    parameters.extend(
        parameter(arg, Parameter.KEYWORD_ONLY, default)
        for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
    )
    return Signature(parameters, return_annotation=annotation_type(fn.returns))


def heading_signature(text: str, line: int) -> tuple[str, Signature]:
    try:
        snippet = f"def {text}:\n    pass\n"
        tree = ast.parse(snippet)
        compile(tree, "<spec signature>", "exec")
        [fn] = tree.body
        if (
            not isinstance(fn, ast.FunctionDef)
            or len(fn.body) != 1
            or not isinstance(fn.body[0], ast.Pass)
            or getattr(fn, "type_params", ())
        ):
            raise ValueError
        return fn.name, signature_of(fn)
    except VerificationError as error:
        raise VerificationError(str(error), stage="parse", line=line) from error
    except (SyntaxError, ValueError) as error:
        raise VerificationError(
            "Invalid Python function signature.", stage="parse", line=line
        ) from error


def core_heading(name: str, signature: Signature) -> str:
    parameters = ", ".join(
        f"{param.name}: {param.annotation.__name__}" for param in signature.parameters.values()
    )
    return f"### `{name}({parameters}) -> {signature.return_annotation.__name__}`"
