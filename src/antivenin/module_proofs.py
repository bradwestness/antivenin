"""Check function bodies and prepare all formal obligations."""

from .errors import VerificationError
from .logic import literal
from .modular import callable_model
from .proof import (
    Proof,
    build_proof,
    obligations_for,
    parameters,
    record_exits,
    signature_parameters,
)
from .records import Record, check_named_type
from .refinement import overlays_for
from .signature import signature_of
from .source import Body, Function, Helpers


def check_functions(path, source, specs, functions, model, interfaces, imports, *, native):
    try:
        helpers, proofs = check_helpers(functions, model, source)
        proofs.update(named_refinements(interfaces, helpers, model, source))
    except VerificationError as error:
        return {}, {}, [error.diagnostic(path, file=source)]

    exports = {}
    for spec in specs:
        name = spec.function.name
        fn = functions[name]
        names = parameters(spec)
        try:
            if (signature := signature_of(fn)) != spec.signature:
                raise VerificationError(
                    f"Expected {spec.signature}, found {signature}.", stage="export", line=fn.lineno
                )
            validate_signature(signature, model.records, fn.lineno)
            body = Body(
                Function(fn, signature),
                Helpers(helpers, spec.overflow, model, imports),
                (name,),
                native=native,
            )
            paths = body.lower(names)
        except VerificationError as error:
            return {}, {}, [error.diagnostic(path, file=source, target=name)]
        if native:
            if body.checks:
                proofs[name] = Proof(
                    names,
                    literal(True),
                    obligations_for(body.checks, source),
                    overflow=spec.overflow,
                    records=model,
                )
            continue
        try:
            proof = build_proof(
                spec,
                names,
                paths,
                model.constants,
                body_checks=body.checks,
                source=source,
                records=model,
                host_terms=tuple(body.helpers.host_terms.values()),
            )
            if body.function.ports and not (spec.function.contracts or proof.obligations):
                continue
            proofs[name] = proof
            proofs.update(overlays_for(interfaces, spec, paths, proofs[name]))
            if not body.function.ports and (export := callable_model(spec, names, paths, proof)):
                exports[name] = export
        except VerificationError as error:
            return {}, {}, [error.diagnostic(path, target=name)]
    return proofs, exports, []


def validate_signature(signature, records, line):
    for param in signature.parameters.values():
        check_named_type(param.annotation, records, line)
    check_named_type(signature.return_annotation, records, line)


def check_helpers(functions, model, source):
    overflow = model.overflow
    helpers = {}
    for name, node in sorted(functions.items()):
        if name.startswith("_"):
            helper = Function(node, signature_of(node))
            validate_signature(helper.signature, model.records, node.lineno)
            if helper.ports:
                raise VerificationError(
                    "Private helpers cannot take capability ports.",
                    stage="capabilities",
                    line=node.lineno,
                )
            helpers[name] = helper
    for kind, record in model.records.items():
        if isinstance(record, Record):
            for name, node in record.methods.items():
                signature = signature_of(node, receiver=kind)
                validate_signature(signature, model.records, node.lineno)
                helper = Function(node, signature)
                if helper.ports:
                    raise VerificationError(
                        "Record helper methods cannot take capability ports.",
                        stage="capabilities",
                        line=node.lineno,
                    )
                helpers[f"{kind.name}.{name}"] = helper
    proofs = {}
    for name, helper in helpers.items():
        names = signature_parameters(helper.signature)
        body = Body(helper, Helpers(helpers, overflow, model), (name,))
        paths = body.lower(names)
        checks = obligations_for(body.checks, source) + record_exits(
            paths, model, helper.node.lineno
        )
        if checks:
            proofs[name] = Proof(names, literal(True), checks, overflow=overflow, records=model)
    return helpers, proofs


def named_refinements(interfaces, helpers, model, source):
    from dataclasses import replace

    proofs = {}
    for interface in interfaces:
        if interface.target is None:
            continue
        for method in interface.methods:
            name = f"{interface.target.name}.{method.function.name}"
            implementation = helpers.get(name)
            if implementation is None:
                raise VerificationError(f"Missing implementation of {name!r}.", stage="export")
            signature = implementation.signature
            public = signature.replace(parameters=list(signature.parameters.values())[1:])
            if public != method.signature:
                raise VerificationError(
                    f"Signature for {name!r} differs from interface {interface.name!r}.",
                    stage="export",
                    line=implementation.node.lineno,
                )
            body = Body(implementation, Helpers(helpers, model.overflow, model), (name,))
            names = signature_parameters(signature)
            paths = body.lower(names)
            proof = build_proof(
                replace(method, signature=signature),
                names,
                paths,
                interface.constants,
                body_checks=body.checks,
                source=source,
                records=model,
            )
            proofs[f"{name} refines {interface.name}"] = replace(
                proof, contract_file=str(interface.path)
            )
    return proofs
