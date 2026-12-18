"""Recognize the allowed module initializer before compiling its snapshot."""

import __future__

import ast
import hashlib
from dataclasses import dataclass
from types import CodeType

from .errors import VerificationError
from .records import IDENTIFIER, Record, Records, VariantUnion, enum_definition, frozen_record
from .signature import scalar_literal
from .value_types import SCALARS, NamedType, Value

ANNOTATION_IMPORTS = {"Callable": "collections.abc", "Annotated": "typing"}
IMPORTS = {**ANNOTATION_IMPORTS, "dataclass": "dataclasses", "Enum": "enum"}
RESERVED = {*SCALARS, *IMPORTS, "len", "list", "__builtins__", "__name__"}


@dataclass(frozen=True)
class PythonModule:
    functions: dict[str, ast.FunctionDef]
    records: Records
    code: CodeType
    imports: frozenset[str]
    type_imports: dict[str, str]
    constants: dict[str, Value]
    digest: str
    source: bytes


def pure_import(node: ast.stmt) -> str | None:
    if (
        isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.level == 0
        and len(node.names) == 1
        and node.names[0].asname is None
        and IMPORTS.get(node.names[0].name) == node.module
    ):
        return node.names[0].name
    return None


def module_definitions(
    body: list[ast.stmt], imported: set[str], external: Records
) -> tuple[dict[str, ast.FunctionDef], Records, dict[str, Value]]:
    functions = {}
    constants = {}
    records: Records = external.copy()
    declared = RESERVED | {kind.name for kind in records}
    for node in body:
        name = declaration_name(node)
        if name in declared or not IDENTIFIER.fullmatch(name):
            raise VerificationError(
                f"Invalid, duplicate or reserved definition {name!r}.", line=node.lineno
            )
        declared.add(name)
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list or getattr(node, "type_params", ()):
                raise VerificationError(
                    "Decorated or generic functions are outside the draft profile.",
                    stage="capabilities",
                    line=node.lineno,
                )
            functions[node.name] = node
        elif isinstance(node, ast.Assign) and not variant_union(node.value):
            constants[name] = module_literal(node.value)
        else:
            if functions:
                raise VerificationError("Declare named types before functions.", line=node.lineno)
            definition = type_definition(node, name, imported, records)
            records[definition.kind] = definition
    return functions, records, constants


def variant_union(node: ast.expr) -> bool:
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)


def module_literal(node: ast.expr) -> Value:
    try:
        value = scalar_literal(node)
        if type(value) is int:
            str(value)
    except ValueError as error:
        raise VerificationError(str(error), stage="capabilities", line=node.lineno) from error
    return value


def declaration_name(node: ast.stmt) -> str:
    match node:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name):
            return name
        case ast.Assign(targets=[ast.Name(id=name)]):
            return name
    raise VerificationError(
        "Verified modules allow safe imports, literal constants, type declarations, and plain functions.",
        stage="capabilities",
        line=node.lineno,
    )


def type_definition(node, name, imported, records):
    if isinstance(node, ast.Assign):
        variants = union_members(node.value, records)
        if len(set(variants)) != len(variants):
            raise VerificationError("Variant union members must be distinct.", line=node.lineno)
        return VariantUnion(NamedType(name), tuple(variants))
    if (
        node.bases
        and len(node.bases) == 1
        and isinstance(node.bases[0], ast.Name)
        and node.bases[0].id == "Enum"
    ):
        if "Enum" not in imported:
            raise VerificationError(
                "Import Enum from enum before declaring variants.", line=node.lineno
            )
        return enum_definition(node)
    if "dataclass" not in imported:
        raise VerificationError(
            "Import dataclass from dataclasses before declaring records.", line=node.lineno
        )
    return frozen_record(node, records)


def union_members(node: ast.expr, records: Records) -> list[NamedType]:
    match node:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return union_members(left, records) + union_members(right, records)
        case ast.Name(id=name) if isinstance(records.get(NamedType(name)), Record):
            return [NamedType(name)]
    raise VerificationError(
        "Variant unions must contain declared frozen records.", line=node.lineno
    )


def without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            return body[1:]
    return body


def postponed_annotations(module: ast.Module, body: list[ast.stmt]) -> tuple[list[ast.stmt], int]:
    match body:
        case [
            ast.ImportFrom(
                module="__future__", level=0, names=[ast.alias(name="annotations", asname=None)]
            ) as directive,
            *rest,
        ]:
            module.body.remove(directive)
            return rest, __future__.annotations.compiler_flag
    return body, 0


def parse_python(
    source: bytes,
    file: str,
    linked: dict[str, set[str]] | None = None,
    linked_types: dict[str, Records] | None = None,
) -> PythonModule:
    try:
        module = ast.parse(source, filename=file)
        body, flags = postponed_annotations(module, without_docstring(module.body))
        imported, linked_aliases = set(), set()
        external, type_imports = {}, {}
        while body and isinstance(body[0], (ast.Import, ast.ImportFrom)):
            declaration, *body = body
            if name := pure_import(declaration):
                imported.add(name)
            elif types := resolve_type_import(declaration, linked or {}, linked_types or {}):
                for kind, (alias, record) in types.items():
                    if kind in external or kind.name in RESERVED:
                        raise VerificationError(
                            f"Duplicate or reserved imported type {kind.name!r}."
                        )
                    external[kind] = record
                    type_imports[kind.name] = alias
            else:
                linked_aliases.add(verify_linked_import(declaration, linked or {}))
            module.body.remove(declaration)
        functions, records, constants = module_definitions(body, imported, external)
        if linked_aliases.intersection({*functions, *constants, *(kind.name for kind in records)}):
            raise VerificationError(
                "A verified definition shadows a linked module alias.", stage="capabilities"
            )
        check_annotation_imports(body, imported)
        code = compile(module, file, "exec", flags=flags, dont_inherit=True)
    except SyntaxError as error:
        raise VerificationError(error.msg, line=error.lineno) from error
    return PythonModule(
        functions,
        records,
        code,
        frozenset(linked_aliases),
        type_imports,
        constants,
        hashlib.sha256(source).hexdigest(),
        source,
    )


def resolve_type_import(node, linked, linked_types):
    if not isinstance(node, ast.ImportFrom) or node.module is None:
        return {}
    module = "." * node.level + node.module
    result = {}
    for member in node.names:
        kind = NamedType(member.name)
        matches = [
            (alias, linked_types[alias][kind])
            for alias, sources in linked.items()
            if module in sources and kind in linked_types.get(alias, {})
        ]
        if member.asname is not None or len(matches) != 1 or kind in result:
            raise VerificationError(
                f"Import {member.name!r} must name one declared VerifiedMark type.",
                stage="capabilities",
                line=node.lineno,
            )
        result[kind] = matches[0]
    return result


def verify_linked_import(node: ast.stmt, linked: dict[str, set[str]]) -> str:
    match node:
        case ast.Import(names=[ast.alias(name=name, asname=alias)]):
            module = name
        case ast.ImportFrom(module=None, level=1, names=[ast.alias(name=name, asname=alias)]):
            module = "." + name
        case _:
            module, name, alias = "", "", None
    local = alias or name
    if local in RESERVED or module not in linked.get(local, ()):
        raise VerificationError(
            "Python imports must match a declared local VerifiedMark dependency.",
            stage="capabilities",
            line=node.lineno,
        )
    return local


def annotation_nodes(node: ast.stmt):
    match node:
        case ast.FunctionDef(args=args):
            yield node.returns
            yield from (arg.annotation for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs))
        case ast.ClassDef(body=body):
            yield from (field.annotation for field in body if isinstance(field, ast.AnnAssign))
            for method in body:
                if isinstance(method, ast.FunctionDef):
                    yield from annotation_nodes(method)


def check_annotation_imports(body: list[ast.stmt], imported: set[str]) -> None:
    missing = ANNOTATION_IMPORTS.keys() - imported
    for declaration in body:
        for annotation in filter(None, annotation_nodes(declaration)):
            for node in ast.walk(annotation):
                if isinstance(node, ast.Name) and node.id in missing:
                    module = ANNOTATION_IMPORTS[node.id]
                    raise VerificationError(
                        f"Annotation requires 'from {module} import {node.id}'.", line=node.lineno
                    )
