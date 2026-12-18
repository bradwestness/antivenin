"""Resolve local interface specs and construct behavioral-subtyping proofs."""

import re
from dataclasses import dataclass
from pathlib import Path

from verifiedmark import SpecDocument, parse_document

from .constants import constants_for
from .document import FunctionSpec, MarkdownAdapter, adapt, declared_capabilities, functions_in
from .errors import VerificationError
from .logic import Term
from .manifests import effective_document
from .proof import Obligation, Proof, build_proof, parameters
from .source import ReturnPath
from .value_types import Value

INTERFACE_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9-]*(?:/[A-Za-z_][A-Za-z_0-9-]*)*")


@dataclass(frozen=True)
class Interface:
    name: str
    path: Path
    methods: list[FunctionSpec]
    constants: dict[str, Value]


def resolve_interfaces(path: Path, document: SpecDocument) -> list[Interface]:
    interfaces = []
    caps = declared_capabilities(document)
    for reference in document.implements:
        if reference.target is not None or INTERFACE_NAME.fullmatch(reference.interface) is None:
            raise VerificationError(
                "Expected a module-level local interface name.",
                stage="dependencies",
                line=reference.line,
            )
        folder = path.parent.resolve()
        basename = reference.interface.rsplit("/", 1)[-1]
        target = path.parent / f"{basename}.py.v.md"
        if target.resolve().parent != folder or not target.is_file():
            raise VerificationError(
                f"Could not resolve local interface {reference.interface!r}.",
                stage="dependencies",
                line=reference.line,
            )
        interface, markdown = read_interface(target, reference.interface, reference.line)
        interface = effective_document(target, interface)
        if caps - declared_capabilities(interface):
            raise VerificationError(
                "Implementation permissions exceed the interface ceiling.",
                stage="capabilities",
                line=reference.line,
            )
        interfaces.append(
            Interface(
                interface.name,
                target,
                interface_methods(target, interface, markdown),
                constants_for(interface),
            )
        )
    return interfaces


def read_interface(path: Path, name: str, line: int) -> tuple[SpecDocument, MarkdownAdapter]:
    adapted, markdown = adapt(path.read_text(encoding="utf-8"))
    parsed = parse_document(adapted, spec_path=str(path))
    doc = parsed.spec
    if doc is None or doc.document_kind != "interface":
        raise VerificationError(
            f"{name!r} does not resolve to a valid interface.", stage="dependencies", line=line
        )
    if doc.name != name:
        raise VerificationError(
            f"Interface document ID {doc.name!r} does not match {name!r}.",
            stage="dependencies",
            line=line,
        )
    return doc, markdown


def interface_methods(
    path: Path, document: SpecDocument, markdown: MarkdownAdapter
) -> list[FunctionSpec]:
    if path.with_name(path.name.removesuffix(".v.md")).exists():
        raise VerificationError(
            "An interface spec cannot have a paired Python artifact.", stage="export"
        )
    specs = functions_in(document, markdown)
    check_interface_contracts(specs, constants_for(document))
    return specs


def check_interface_contracts(specs: list[FunctionSpec], constants: dict[str, Value]) -> None:
    for spec in specs:
        names = parameters(spec)
        result = Term(spec.signature.return_annotation, "interface_result")
        build_proof(spec, names, [ReturnPath((), result)], constants)


def overlays_for(
    interfaces: list[Interface], spec: FunctionSpec, paths: list[ReturnPath], actual: Proof
) -> dict[str, Proof]:
    overlays = {}
    for interface in interfaces:
        for method in interface.methods:
            if method.function.name != spec.function.name:
                continue
            overlay = build_proof(method, actual.names, paths, interface.constants)
            obligations = [
                Obligation(
                    actual.given,
                    method.function.line,
                    "Implementation strengthens interface preconditions.",
                ),
                *overlay.obligations,
            ]
            overlays[f"{spec.function.name} refines {interface.name}"] = Proof(
                overlay.names, overlay.given, obligations, str(interface.path)
            )
    return overlays


def check_refinement_signatures(interfaces: list[Interface], specs: list[FunctionSpec]) -> None:
    exported = {spec.function.name: spec.signature for spec in specs}
    for interface in interfaces:
        for method in interface.methods:
            name = method.function.name
            if exported.get(name) != method.signature:
                raise VerificationError(
                    f"Signature for {name!r} differs from interface {interface.name!r}.",
                    stage="export",
                )
