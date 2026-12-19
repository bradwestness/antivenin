"""Resolve local interface specs and construct behavioral-subtyping proofs."""

from dataclasses import dataclass, replace
from pathlib import Path

from verifiedmark import SpecDocument

from .constants import constants_for
from .document import (
    FunctionSpec,
    MarkdownAdapter,
    declared_capabilities,
    functions_in,
    verify_function_profile,
)
from .errors import VerificationError
from .invariants import RecordModel, record_model
from .logic import Term, conjunction
from .modular import Callee, contract_model
from .proof import Obligation, Proof, build_proof, integer_domains, parameters
from .records import Records, check_named_type
from .source import ReturnPath
from .value_types import NamedType, Value


@dataclass(frozen=True)
class Interface:
    name: str
    path: Path
    methods: list[FunctionSpec]
    constants: dict[str, Value]
    target: NamedType | None = None
    model: RecordModel | None = None


def compile_interface(
    path: Path,
    document: SpecDocument,
    markdown: MarkdownAdapter,
    records: Records,
    *,
    target: NamedType | None = None,
) -> Interface:
    if markdown.sequences or markdown.state_machines:
        raise VerificationError("An interface cannot declare executable diagrams.", stage="parse")
    if path.with_name(path.name.removesuffix(".v.md")).exists():
        raise VerificationError(
            "An interface spec cannot have a paired Python artifact.", stage="export"
        )
    specs = functions_in(document, markdown)
    constants = constants_for(document)
    model = record_model(document, records, constants)
    check_interface_contracts(specs, constants, model)
    capabilities = declared_capabilities(document)
    for spec in specs:
        verify_function_profile(spec, capabilities)
    return Interface(document.name, path, specs, constants, target, model)


def check_interface_contracts(
    specs: list[FunctionSpec], constants: dict[str, Value], model: RecordModel
) -> None:
    for spec in specs:
        names = parameters(spec)
        result = Term(spec.signature.return_annotation, "interface_result")
        for term in [*names.values(), result]:
            check_named_type(term.sort, model.records, spec.function.line)
        build_proof(spec, names, [ReturnPath((), result)], constants, records=model)


def overlays_for(
    interfaces: list[Interface], spec: FunctionSpec, paths: list[ReturnPath], actual: Proof
) -> dict[str, Proof]:
    overlays = {}
    for interface in interfaces:
        if interface.target is not None:
            continue
        for method in interface.methods:
            if method.function.name != spec.function.name:
                continue
            overlay = build_proof(
                method,
                actual.names,
                paths,
                interface.constants,
                records=interface.model,
                host_terms=actual.host_terms,
                assumptions=actual.assumptions,
            )
            obligations = [
                Obligation(
                    conjunction([integer_domains(actual), actual.given]),
                    method.function.line,
                    "Implementation strengthens interface preconditions.",
                ),
                *overlay.obligations,
            ]
            overlays[f"{spec.function.name} refines {interface.name}"] = replace(
                overlay, obligations=obligations, contract_file=str(interface.path)
            )
    return overlays


def check_refinement_signatures(interfaces: list[Interface], specs: list[FunctionSpec]) -> None:
    exported = {spec.function.name: spec.signature for spec in specs}
    for interface in interfaces:
        if interface.target is not None:
            continue
        for method in interface.methods:
            name = method.function.name
            if exported.get(name) != method.signature:
                raise VerificationError(
                    f"Signature for {name!r} differs from interface {interface.name!r}.",
                    stage="export",
                )


def bound_exports(exports: dict[str, Callee], interface: Interface) -> dict[str, Callee]:
    constrained = {}
    for method in interface.methods:
        callee = exports.get(method.function.name)
        if callee is None:
            continue
        constrained[method.function.name] = contract_model(
            method, interface.constants, interface.model, signature=callee.signature
        )
    return constrained
