"""Python parameter kinds, annotations, and defaults shared by both inputs."""

import ast
import re
from inspect import Parameter, Signature
from types import NoneType

from .errors import VerificationError
from .value_types import (
    BUFFER,
    FIXED_INTS,
    SCALARS,
    NamedType,
    Port,
    Sort,
    Value,
    accepts,
    annotation_name,
    optional_type,
)


def scalar_annotation(node: ast.expr | None) -> Sort:
    match node:
        case ast.Name(id=name) if name in SCALARS:
            return SCALARS[name]
        case ast.Name(id=name) if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
            return NamedType(name)
        case ast.Constant(value=None):
            return NoneType
        case ast.Subscript(value=ast.Name(id="list"), slice=ast.Name(id="int")):
            return BUFFER
        case ast.Subscript(
            value=ast.Name(id="Annotated"),
            slice=ast.Tuple(elts=[ast.Name(id="int"), ast.Constant(value=str(width))]),
        ) if width in FIXED_INTS:
            return FIXED_INTS[width]
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            parts = {scalar_annotation(left), scalar_annotation(right)}
            if NoneType in parts and len(parts) == 2:
                if kind := optional_type(next(iter(parts - {NoneType}))):
                    return kind
    raise VerificationError(
        "Expected a supported primitive or optional scalar annotation.",
        line=getattr(node, "lineno", None),
    )


def annotation_type(node: ast.expr | None, name: str, kind: int) -> Sort | Port:
    match node:
        case ast.Subscript(
            value=ast.Name(id="Callable"), slice=ast.Tuple(elts=[ast.List(elts=inputs), output])
        ):
            for port in Port:
                if (port.parameter, port.inputs, port.returns) == (
                    name,
                    tuple(scalar_annotation(item) for item in inputs),
                    scalar_annotation(output),
                ) and kind is Parameter.KEYWORD_ONLY:
                    return port
            raise VerificationError(
                "Invalid named, keyword-only capability port.", line=node.lineno
            )
        case _:
            return scalar_annotation(node)


def scalar_literal(node: ast.expr) -> Value:
    match node:
        case ast.Constant(value=None):
            return None
        case ast.Constant(value=value) if type(value) in SCALARS.values():
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=value)) if type(value) in {
            int,
            float,
        }:
            return -value
        case _:
            raise VerificationError("Expected a supported primitive literal.", line=node.lineno)


def parameter(node: ast.arg, kind: int, default: ast.expr | None = None) -> Parameter:
    annotation = annotation_type(node.annotation, node.arg, kind)
    value = Parameter.empty if default is None else scalar_literal(default)
    if value is not Parameter.empty and (
        isinstance(annotation, Port) or not accepts(annotation, value)
    ):
        raise VerificationError(
            f"Default for {node.arg!r} must have type {annotation_name(annotation)}.",
            line=node.lineno,
        )
    return Parameter(node.arg, kind, default=value, annotation=annotation)


def signature_of(fn: ast.FunctionDef, receiver: NamedType | None = None) -> Signature:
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
    implicit = None
    if receiver is not None:
        if not positional or defaults[0] is not None:
            raise VerificationError("An instance method needs a required receiver.", line=fn.lineno)
        (argument, kind), *positional = positional
        if argument.annotation is not None and scalar_annotation(argument.annotation) != receiver:
            raise VerificationError(
                "Receiver annotation must match the record type.", line=fn.lineno
            )
        implicit = Parameter(argument.arg, kind, annotation=receiver)
        defaults = defaults[1:]
    parameters = [
        parameter(arg, kind, default)
        for (arg, kind), default in zip(positional, defaults, strict=True)
    ]
    if implicit is not None:
        parameters.insert(0, implicit)
    parameters.extend(
        parameter(arg, Parameter.KEYWORD_ONLY, default)
        for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
    )
    return Signature(parameters, return_annotation=scalar_annotation(fn.returns))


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
        for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
            arg.annotation = portable_annotation(arg.annotation)
        fn.returns = portable_annotation(fn.returns)
        return fn.name, signature_of(fn)
    except VerificationError as error:
        raise VerificationError(str(error), stage="parse", line=line) from error
    except (SyntaxError, ValueError) as error:
        raise VerificationError(
            "Invalid Python function signature.", stage="parse", line=line
        ) from error


def portable_annotation(annotation: ast.expr | None) -> ast.expr | None:
    if isinstance(annotation, ast.Name) and annotation.id == "string":
        return ast.copy_location(ast.Name(id="str", ctx=ast.Load()), annotation)
    if isinstance(annotation, ast.Name) and annotation.id == "unit":
        return ast.copy_location(ast.Constant(value=None), annotation)
    if isinstance(annotation, ast.Name) and annotation.id == "f64":
        return ast.copy_location(ast.Name(id="float", ctx=ast.Load()), annotation)
    if isinstance(annotation, ast.Name) and annotation.id in FIXED_INTS:
        native = ast.parse(f'Annotated[int, "{annotation.id}"]', mode="eval").body
        return ast.copy_location(native, annotation)
    return annotation


def core_heading(name: str, signature: Signature) -> str:
    parameters = ", ".join(
        f"{param.name}: {annotation_name(param.annotation)}"
        for param in signature.parameters.values()
    )
    return f"### `{name}({parameters}) -> {annotation_name(signature.return_annotation)}`"


def ports_for(signature: Signature) -> dict[str, Port]:
    return {
        param.name: param.annotation
        for param in signature.parameters.values()
        if isinstance(param.annotation, Port)
    }
