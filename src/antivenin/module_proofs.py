"""Check function bodies and prepare all formal obligations."""

from dataclasses import dataclass, replace

from .errors import VerificationError
from .logic import Term, conjunction, literal
from .modular import callable_model, contract_model
from .proof import (
    Obligation,
    Proof,
    build_proof,
    integer_domains,
    obligations_for,
    record_exits,
    signature_parameters,
)
from .records import Record, check_named_type
from .refinement import overlays_for
from .signature import signature_of
from .source import Body, Function, Helpers, ReturnPath


@dataclass
class AnalyzedFunction:
    body: Body
    names: dict[str, Term]
    paths: list[ReturnPath]


def analyze_functions(
    path, source, specs, functions, model, imports, capabilities, *, native, borrowed
):
    issues = []
    limits = {spec.function.name: spec.overflow for spec in specs}
    helpers, helper_proofs = {}, {}
    try:
        helpers, helper_proofs = check_helpers(
            {name: node for name, node in functions.items() if name not in limits},
            model,
            source,
            imports,
            borrowed,
            capabilities,
        )
    except VerificationError as error:
        issues.append(error.diagnostic(path, file=source))
    analyzed = {}
    for name, node in functions.items():
        if name not in limits:
            continue
        try:
            signature = signature_of(node)
            validate_signature(signature, model.records, node.lineno)
            function = Function(node, signature)
            names = signature_parameters(signature)
            body = Body(
                function,
                Helpers(helpers, limits.get(name, model.overflow), model, imports),
                (name,),
                native=native,
            )
            paths = body.lower(names)
            validate_ports(function, capabilities)
            analyzed[name] = AnalyzedFunction(body, names, paths)
        except VerificationError as error:
            issues.append(error.diagnostic(path, file=source, target=name))
    if issues:
        stage = "check" if any(issue.stage == "check" for issue in issues) else issues[0].stage
        issues = [issue for issue in issues if issue.stage == stage]
    return analyzed, helpers, helper_proofs, issues


def validate_ports(function, capabilities):
    effects = {port.capability for port in function.ports.values()}
    if effects - capabilities:
        raise VerificationError(
            f"Undeclared capabilities {sorted(effects - capabilities)}.",
            stage="capabilities",
            line=function.node.lineno,
        )


def validate_exports(specs, functions):
    expected = {spec.function.name for spec in specs}
    exported = functions.keys()
    if expected != exported:
        details = (
            f"Missing {sorted(expected - exported)}; undeclared {sorted(exported - expected)}."
        )
        raise VerificationError(
            f"Module definitions differ from the spec. {details}", stage="export"
        )
    for spec in specs:
        fn = functions[spec.function.name].body.function
        if fn.signature != spec.signature:
            raise VerificationError(
                f"Expected {spec.signature}, found {fn.signature}.",
                stage="export",
                line=fn.node.lineno,
            )


def compile_proofs(path, source, specs, functions, model, interfaces, proofs, *, native):
    exports = {}
    for spec in specs:
        name = spec.function.name
        analyzed = functions[name]
        body, names, paths = analyzed.body, analyzed.names, analyzed.paths
        if native:
            if body.checks:
                proofs[name] = Proof(
                    names,
                    literal(True),
                    obligations_for(body.checks, source),
                    overflow=spec.overflow,
                    records=model,
                    host_terms=tuple(body.helpers.host_terms.values()),
                    assumptions=tuple(body.helpers.assumptions),
                )
            continue
        try:
            has_post = any(clause.kind != "given" for clause in spec.function.contracts)
            has_iface = any(spec.function.name in iface.methods for iface in interfaces)
            checks = [*body.checks, *(body.raise_checks if has_post or has_iface else ())]
            proof = build_proof(
                spec,
                names,
                paths,
                model.constants,
                body_checks=checks,
                source=source,
                records=model,
                host_terms=tuple(body.helpers.host_terms.values()),
                assumptions=tuple(body.helpers.assumptions),
            )
            domain = integer_domains(replace(proof, host_terms=()))
            if paths and (not body.raise_checks or has_post or has_iface):
                exports[name] = callable_model(spec, names, paths, proof, domain)
            if body.function.ports and not (spec.function.contracts or proof.obligations):
                continue
            proofs[name] = proof
            proofs.update(overlays_for(interfaces, spec, paths, proofs[name]))
        except VerificationError as error:
            return {}, {}, [error.diagnostic(path, target=name)]
    return proofs, exports, []


def validate_signature(signature, records, line):
    for param in signature.parameters.values():
        check_named_type(param.annotation, records, line)
    check_named_type(signature.return_annotation, records, line)


def check_helpers(functions, model, source, imports, borrowed, capabilities):
    overflow = model.overflow
    helpers = {}
    for name, node in sorted(functions.items()):
        helper = Function(node, signature_of(node))
        validate_signature(helper.signature, model.records, node.lineno)
        helpers[name] = helper
    for kind, record in model.records.items():
        if isinstance(record, Record) and kind.name not in borrowed:
            for name, node in record.methods.items():
                signature = signature_of(node, receiver=kind)
                validate_signature(signature, model.records, node.lineno)
                helper = Function(node, signature)
                helpers[f"{kind.name}.{name}"] = helper
    proofs = {}
    for name, helper in helpers.items():
        names = signature_parameters(helper.signature)
        body = Body(helper, Helpers(helpers, overflow, model, imports), (name,))
        paths = body.lower(names)
        validate_ports(helper, capabilities)
        checks = obligations_for(body.checks, source) + record_exits(
            paths, model, helper.node.lineno
        )
        if checks:
            proofs[name] = Proof(
                names,
                literal(True),
                checks,
                overflow=overflow,
                records=model,
                host_terms=tuple(body.helpers.host_terms.values()),
                assumptions=tuple(body.helpers.assumptions),
            )
    return helpers, proofs


def named_refinements(interfaces, helpers, model, source, imports):
    proofs, exports = {}, {}
    for interface in interfaces:
        if interface.target is None:
            continue
        members = exports.setdefault((interface.name, interface.target.name), {})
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
            body = Body(implementation, Helpers(helpers, model.overflow, model, imports), (name,))
            names = signature_parameters(signature)
            paths = body.lower(names)
            typed_method = replace(method, signature=signature)
            proof = build_proof(
                typed_method,
                names,
                paths,
                interface.constants,
                body_checks=body.checks,
                source=source,
                records=interface.model,
                host_terms=tuple(body.helpers.host_terms.values()),
                assumptions=tuple(body.helpers.assumptions),
            )
            receiver = next(iter(names.values()))
            valid_self = conjunction(
                [Term(bool, check.formula) for check in model.constraints(receiver)]
            )
            actual_domain = integer_domains(replace(proof, overflow=model.overflow, records=model))
            obligation = Obligation(
                actual_domain,
                method.function.line,
                "Implementation strengthens the interface input domain.",
            )
            overlay = replace(
                proof,
                given=conjunction([valid_self, proof.given]),
                obligations=[obligation, *proof.obligations],
                contract_file=str(interface.path),
            )
            proofs[f"{name} refines {interface.name}"] = overlay
            members[name] = contract_model(
                typed_method,
                interface.constants,
                interface.model,
                signature=signature,
                extra_precondition=valid_self,
            )
    return proofs, exports
