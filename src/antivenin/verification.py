"""Connect the Core parser, static checker, proof engine, and example runner."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import CodeType

from verifiedmark import (
    Diagnostic,
    SpecDocument,
    SpecExpectFailure,
    SpecPermissions,
    parse_document,
)

from .constants import constants_for
from .dependencies import Dependencies, resolve
from .discovery import discover, local_review_pair, missing_review_pair
from .document import (
    FunctionSpec,
    MarkdownAdapter,
    adapt,
    declared_capabilities,
    functions_in,
    verify_function_profile,
)
from .errors import VerificationError, earliest_diagnostics
from .examples import Example, FixtureData, examples_for
from .execution import run_examples as run_examples
from .execution import run_pipeline
from .execution import run_scenarios as run_scenarios
from .fuzz import Fuzz, fuzz_for
from .interaction import Sequence, compile_sequence, validate_sequence_bindings
from .invariants import RecordModel, record_model
from .linking import binding_overlays, collect_records, link_dependencies
from .manifests import MANIFEST, effective_document, validate_manifest
from .metrics import Metrics, run_measured
from .modular import Callee
from .module_proofs import analyze_functions, compile_proofs, named_refinements, validate_exports
from .mutation import MutationInput
from .native import EXPECTED_FAILURE_KINDS, NativeTest, expected_parse_failure, expects_failures
from .preflight import validate_executable_syntax
from .proof import Proof
from .proof_selection import prove_selected
from .python_module import parse_python
from .records import Records
from .refinement import Interface, check_refinement_signatures, compile_interface
from .reports import collect_checked_inputs, verification_report
from .scenarios import Scenario, scenarios_for
from .simulation import Simulation, simulations_for
from .solver import SolverInput
from .state_machine import StateMachine, compile_machine
from .value_types import NamedType


@dataclass(frozen=True)
class CheckedModule:
    path: Path
    code: CodeType
    proofs: dict[str, Proof]
    examples: list[Example]
    scenarios: list[Scenario]
    fuzz: list[Fuzz]
    simulations: list[Simulation]
    tests: list[NativeTest]
    expected: SpecExpectFailure | None
    sequences: list[Sequence] = field(default_factory=list)
    state_machines: list[StateMachine] = field(default_factory=list)
    exports: dict[str, Callee] = field(default_factory=dict)
    children: dict[str, "CheckedModule"] = field(default_factory=dict)
    linked_modules: list["CheckedModule"] = field(default_factory=list)
    digest: str = ""
    source_digest: str = ""
    dependency_digests: tuple[tuple[str, str], ...] = ()
    mutation: MutationInput | None = None
    records: Records = field(default_factory=dict)
    model: RecordModel | None = None
    type_imports: dict[str, str] = field(default_factory=dict)
    named_exports: dict[tuple[str, str], dict[str, Callee]] = field(default_factory=dict)
    imported_modules: dict[str, "CheckedModule"] = field(default_factory=dict)
    foreign_imports: frozenset[str] = field(default_factory=frozenset)
    foreign_runtimes: dict[str, dict[str, Callable]] = field(default_factory=dict)
    document_kind: str = "behavior"
    effective_permissions: SpecPermissions = field(
        default_factory=lambda: SpecPermissions("only", ["pure"])
    )
    effective_overflow: str = "unbounded"
    effective_limits: tuple[tuple[str, str], ...] = ()
    checked_inputs: tuple[tuple[str, str], ...] = ()
    specs: tuple[FunctionSpec, ...] = ()
    interfaces: tuple[Interface, ...] = ()
    unchecked_exports: int = 0


@dataclass(frozen=True)
class ParsedSpec:
    path: Path
    document: SpecDocument
    markdown: MarkdownAdapter
    digest: str


@dataclass
class Scan:
    checked: list[CheckedModule] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    count: int = 0
    expected_failures: int = 0


@dataclass
class Counters:
    proofs: int = 0
    examples: int = 0
    scenarios: int = 0
    tests: int = 0
    fuzz_runs: int = 0
    simulations: int = 0
    sequences: int = 0
    state_machines: int = 0
    stub_passed: int = 0
    stub_total: int = 0


def check_module(
    path: Path, *, attestations: Path | None = None
) -> tuple[CheckedModule | None, list[Diagnostic]]:
    checked, issues, _ = prepare(path, attestations=attestations)
    return checked, issues


def prepare(
    path: Path, *, attestations: Path | None = None
) -> tuple[CheckedModule | None, list[Diagnostic], SpecExpectFailure | None]:
    parsed, diagnostics, expected = parse_spec_file(path)
    if parsed is None:
        return None, diagnostics, expected
    return prepare_parsed(parsed, attestations=attestations)


def parse_spec_file(
    path: Path,
) -> tuple[ParsedSpec | None, list[Diagnostic], SpecExpectFailure | None]:
    text = ""
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
        adapted, markdown = adapt(text)
        result = parse_document(adapted, spec_path=str(path))
        if result.spec is None:
            return None, result.diagnostics, expected_parse_failure(text)
        validate_executable_syntax(result.spec, markdown)
        if path.name == MANIFEST:
            validate_manifest(path, result.spec, markdown)
        document = effective_document(path, result.spec, markdown)
        if path.name != MANIFEST:
            functions_in(document, markdown)
        return ParsedSpec(path, document, markdown, hashlib.sha256(raw).hexdigest()), [], None
    except VerificationError as error:
        return None, [error.diagnostic(path)], expected_parse_failure(text)
    except UnicodeDecodeError as error:
        line = raw[: error.start].replace(b"\r\n", b"\n").replace(b"\r", b"\n").count(b"\n") + 1
        return (
            None,
            [Diagnostic("parse", "Specification must be UTF-8.", spec=str(path), line=line)],
            None,
        )
    except OSError as error:
        return (
            None,
            [Diagnostic("tool", f"Could not read specification: {error}", spec=str(path))],
            None,
        )
    except ValueError as error:
        return (
            None,
            [Diagnostic("parse", str(error), spec=str(path), line=1)],
            expected_parse_failure(text),
        )
    except RecursionError:
        return (
            None,
            [Diagnostic("parse", "Specification nests too deeply.", spec=str(path))],
            expected_parse_failure(text),
        )


def prepare_parsed(
    parsed: ParsedSpec, *, attestations: Path | None = None
) -> tuple[CheckedModule | None, list[Diagnostic], SpecExpectFailure | None]:
    path, document = parsed.path, parsed.document
    expected = document.expect_failure if document.document_kind in EXPECTED_FAILURE_KINDS else None
    try:
        checked, issues = read_and_check_module(
            path, document, parsed.markdown, attestations=attestations
        )
        if checked is not None:
            checked = replace(checked, digest=parsed.digest)
        return checked, issues, expected
    except VerificationError as error:
        return None, [error.diagnostic(path)], expected
    except (OSError, UnicodeError) as error:
        return (
            None,
            [Diagnostic("tool", f"Could not read specification: {error}", spec=str(path))],
            None,
        )
    except RecursionError:
        return (
            None,
            [Diagnostic("check", "Source or specification nests too deeply.", spec=str(path))],
            expected,
        )


def _stub_module(
    path: Path, document: SpecDocument, graph: Dependencies, linked: list[CheckedModule]
) -> CheckedModule:
    return CheckedModule(
        path,
        compile("", str(path), "exec"),
        {},
        [],
        [],
        [],
        [],
        [],
        None,
        linked_modules=linked,
        document_kind=document.document_kind,
        effective_permissions=document.permissions,
        effective_overflow=document.limits.overflow,
        effective_limits=tuple(sorted(document.limits.directives.items())),
        checked_inputs=collect_checked_inputs(path, None, "", graph, linked),
    )


def read_and_check_module(
    path: Path,
    document: SpecDocument,
    markdown: MarkdownAdapter,
    graph: Dependencies | None = None,
    *,
    attestations: Path | None = None,
) -> tuple[CheckedModule | None, list[Diagnostic]]:
    entry = graph is None
    graph = resolve(path, document, markdown, attestations=attestations) if graph is None else graph
    constants = constants_for(document) if path.name != MANIFEST else {}
    deps = link_dependencies(path, graph, entry, read_and_check_module, constants)
    children, linked, imports, sources = deps.children, deps.linked, deps.imports, deps.sources
    if path.name == MANIFEST:
        return _stub_module(path, document, graph, linked), []
    if document.document_kind == "interface":
        records = collect_records(children.values())
        compile_interface(path, document, markdown, records)
        return _stub_module(path, document, graph, []), []
    export_names = {fn.name for fn in document.functions}
    for sequence in markdown.sequences:
        validate_sequence_bindings(sequence, document.name, export_names, deps.sequence_targets)
    specs = functions_in(document, markdown)
    native = document.document_kind == "tests"
    source = path.with_name(path.name.removesuffix(".v.md"))
    try:
        module = read_artifact(source, graph.root, sources, children)
        inherited = tuple(
            children[alias].model
            for alias in dict.fromkeys(module.type_imports.values())
            if children[alias].model is not None
        )
        model = record_model(
            document, module.records, constants, inherited, source_constants=module.constants
        )
    except VerificationError as error:
        return None, [error.diagnostic(path, file=source)]
    except OSError as error:
        return None, [
            Diagnostic("tool", f"Could not read module: {error}", spec=str(path), file=str(source))
        ]
    capabilities = declared_capabilities(document)
    aliases = module.imports | set(module.type_imports.values())
    active_imports = {alias: imports[alias] for alias in aliases}
    functions, helpers, preliminary, issues = analyze_functions(
        path,
        source,
        specs,
        module.functions,
        model,
        active_imports,
        capabilities,
        native=native,
        borrowed=module.type_imports,
    )
    if issues:
        return None, issues
    try:
        for spec in specs:
            verify_function_profile(spec, capabilities)
        validate_exports(specs, functions)
        interfaces = [
            compile_interface(
                abstract.path,
                abstract.document,
                abstract.markdown,
                module.records,
                target=NamedType(target) if target else None,
            )
            for abstract, target in graph.refinements.get(path.resolve(), ())
        ]
        interfaces.extend(binding_overlays(path, graph, module.records))
        check_refinement_signatures(interfaces, specs)
        refinement_proofs, named_exports = named_refinements(
            interfaces, helpers, model, source, active_imports
        )
        preliminary.update(refinement_proofs)
    except VerificationError as error:
        return None, [error.diagnostic(path, file=source)]
    proofs, exports, issues = compile_proofs(
        path, source, specs, functions, model, interfaces, preliminary, native=native
    )
    if issues:
        return None, issues
    data = FixtureData(path, constants, module.records)
    scenarios = [scenario for spec in specs for scenario in scenarios_for(spec, specs, data)]
    prepared_examples = [example for spec in specs for example in examples_for(spec, data)]
    fuzz = [plan for spec in specs for plan in fuzz_for(spec, constants, specs, module.records)]
    simulations = [
        plan for spec in specs for plan in simulations_for(spec, specs, constants, module.records)
    ]
    sequences = [
        compile_sequence(
            sequence,
            specs,
            FixtureData(path, constants, module.records),
            module_name=document.name,
            imported_targets=deps.sequence_targets,
        )
        for sequence in markdown.sequences
    ]
    machines = [
        compile_machine(block, line, specs, module.records)
        for block, line in zip(document.state_machines, markdown.state_machines, strict=True)
    ]
    tests = (
        [
            NativeTest(spec.function.name, spec.function.line, spec.signature.return_annotation)
            for spec in specs
        ]
        if native
        else []
    )
    expected = document.expect_failure if document.document_kind in EXPECTED_FAILURE_KINDS else None
    foreign_used = frozenset(module.imports & deps.foreign)
    return CheckedModule(
        path,
        module.code,
        proofs,
        prepared_examples,
        scenarios,
        fuzz,
        simulations,
        tests,
        expected,
        sequences,
        machines,
        exports,
        {alias: children[alias] for alias in children if alias in aliases},
        linked,
        records=module.records,
        model=model,
        source_digest=module.digest,
        dependency_digests=tuple(
            (
                dep.path.as_posix(),
                f"{dep.digest}:{dep.wasm_digest}" if dep.wasm_digest else dep.digest,
            )
            for dep in graph.nodes.values()
        ),
        type_imports=module.type_imports,
        named_exports=named_exports,
        imported_modules=children,
        foreign_imports=foreign_used,
        foreign_runtimes=deps.foreign_runtimes,
        document_kind=document.document_kind,
        effective_permissions=document.permissions,
        effective_overflow=document.limits.overflow,
        effective_limits=tuple(sorted(document.limits.directives.items())),
        checked_inputs=collect_checked_inputs(path, source, module.digest, graph, linked),
        specs=tuple(specs),
        interfaces=tuple(interfaces),
        unchecked_exports=(
            sum(1 for item in document.functions if item.unchecked_reason is not None)
            if document.document_kind == "behavior"
            else 0
        ),
        mutation=None
        if native
        or capabilities
        or linked
        or foreign_used
        or document.implements
        or expected is not None
        else MutationInput(module.source, tuple(specs)),
    ), []


def read_artifact(source: Path, workspace: Path, imports: dict[str, set[str]], children):
    if not source.is_file():
        raise VerificationError("Missing paired Python module.", stage="export")
    if not source.resolve().is_relative_to(workspace):
        raise VerificationError("Paired Python module escapes its workspace.", stage="dependencies")
    return parse_python(
        source.read_bytes(),
        str(source),
        imports,
        {alias: child.records for alias, child in children.items()},
    )


def scan(
    paths: list[Path],
    *,
    verify: bool = False,
    required_specs: tuple[Path, ...] = (),
    attestations: Path | None = None,
) -> Scan:
    required = set(required_specs)
    specs, diagnostics = discover(paths, required=required)
    checked = Scan(diagnostics=diagnostics, count=len(specs))
    parsed_specs = []
    for path in specs:
        if parsed := _parse_scan_spec(path, checked, verify=verify, required=path in required):
            parsed_specs.append(parsed)
    if checked.diagnostics:
        checked.diagnostics = earliest_diagnostics(checked.diagnostics)
        return checked
    for parsed in parsed_specs:
        module, issues, expected = prepare_parsed(parsed, attestations=attestations)
        if parsed.path not in required and verify and expects_failures(expected, issues):
            checked.expected_failures += 1
        else:
            checked.diagnostics.extend(issues)
        if module is not None:
            checked.checked.append(module)
    checked.diagnostics = earliest_diagnostics(checked.diagnostics)
    return checked


def _parse_scan_spec(
    path: Path, checked: Scan, *, verify: bool, required: bool
) -> ParsedSpec | None:
    if required and not local_review_pair(path):
        checked.diagnostics.append(missing_review_pair(path))
        return None
    parsed, issues, expected = parse_spec_file(path)
    if (
        required
        and parsed is not None
        and (
            parsed.document.document_kind != "behavior"
            or parsed.document.expect_failure is not None
        )
    ):
        checked.diagnostics.append(missing_review_pair(path))
    elif not required and verify and expects_failures(expected, issues):
        checked.expected_failures += 1
    else:
        checked.diagnostics.extend(issues)
    return parsed


def run(
    paths: list[Path],
    *,
    proof: bool,
    z3: SolverInput = "z3",
    required_specs: tuple[Path, ...] = (),
    functions: tuple[str, ...] | None = None,
    metrics: Metrics | None = None,
    attestations: Path | None = None,
) -> dict:
    checked = scan(paths, verify=proof, required_specs=required_specs, attestations=attestations)
    counters = Counters()
    if functions is not None:
        prove_selected(checked, z3, counters, functions)
        return verification_report(checked, counters, "prove")
    measured = {}
    if proof:
        if metrics is None:
            run_pipeline(checked, z3, counters)
        else:
            measured = run_measured(checked, z3, counters, metrics)
    report = verification_report(checked, counters, "verify" if proof else "check")
    if measured:
        report["summary"].update(measured["summary"])
        report["extensions"]["measurements"] = measured["measurements"]
    return report
