"""Connect the Core parser, static checker, proof engine, and example runner."""

import hashlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import CodeType

from verifiedmark import Diagnostic, SpecDocument, SpecExpectFailure, build_report, parse_document

from . import CORE_CONFORMANCE, PROFILE, __version__
from .constants import constants_for
from .dependencies import Dependencies, resolve
from .discovery import discover, local_review_pair, missing_review_pair
from .document import (
    MarkdownAdapter,
    adapt,
    declared_capabilities,
    functions_in,
    verify_function_profile,
)
from .errors import VerificationError, earliest_diagnostics
from .examples import (
    Example,
    FixtureData,
    examples_for,
)
from .execution import run_examples as run_examples
from .execution import run_pipeline
from .execution import run_scenarios as run_scenarios
from .fuzz import Fuzz, fuzz_for
from .interaction import Sequence, compile_sequence
from .invariants import RecordModel, record_model
from .manifests import MANIFEST, effective_document, validate_manifest, workspace_root
from .modular import Callee
from .module_proofs import analyze_functions, compile_proofs, named_refinements, validate_exports
from .native import NativeTest, expected_parse_failure, expects_failure
from .preflight import validate_executable_syntax
from .proof import Proof
from .python_module import parse_python
from .records import Records
from .refinement import (
    Interface,
    bound_exports,
    check_refinement_signatures,
    compile_interface,
)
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
    records: Records = field(default_factory=dict)
    model: RecordModel | None = None
    type_imports: dict[str, str] = field(default_factory=dict)
    named_exports: dict[tuple[str, str], dict[str, Callee]] = field(default_factory=dict)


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


def check_module(path: Path) -> tuple[CheckedModule | None, list[Diagnostic]]:
    checked, issues, _ = prepare(path)
    return checked, issues


def prepare(path: Path) -> tuple[CheckedModule | None, list[Diagnostic], SpecExpectFailure | None]:
    parsed, diagnostics, expected = parse_spec_file(path)
    if parsed is None:
        return None, diagnostics, expected
    return prepare_parsed(parsed)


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
    parsed: ParsedSpec,
) -> tuple[CheckedModule | None, list[Diagnostic], SpecExpectFailure | None]:
    path, document = parsed.path, parsed.document
    expected = document.expect_failure if document.document_kind == "tests" else None
    try:
        checked, issues = read_and_check_module(path, document, parsed.markdown)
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


def read_and_check_module(
    path: Path, document: SpecDocument, markdown: MarkdownAdapter, graph: Dependencies | None = None
) -> tuple[CheckedModule | None, list[Diagnostic]]:
    entry = graph is None
    graph = resolve(path, document, markdown) if graph is None else graph
    children, linked, imports, sources = dependency_modules(path, graph, entry)
    if path.name == MANIFEST:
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
        ), []
    if document.document_kind == "interface":
        records = collect_records(children.values())
        compile_interface(path, document, markdown, records)
        return CheckedModule(path, compile("", str(path), "exec"), {}, [], [], [], [], [], None), []
    specs = functions_in(document, markdown)
    native = document.document_kind == "tests"
    constants = constants_for(document)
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
        compile_sequence(sequence, specs, FixtureData(path, constants, module.records))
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
    return CheckedModule(
        path,
        module.code,
        proofs,
        prepared_examples,
        scenarios,
        fuzz,
        simulations,
        tests,
        document.expect_failure,
        sequences,
        machines,
        exports,
        {alias: children[alias] for alias in children if alias in aliases},
        linked,
        records=module.records,
        model=model,
        source_digest=module.digest,
        dependency_digests=tuple((dep.path.as_posix(), dep.digest) for dep in graph.nodes.values()),
        type_imports=module.type_imports,
        named_exports=named_exports,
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


def collect_records(modules) -> Records:
    records: Records = {}
    for module in modules:
        for kind, definition in module.records.items():
            if kind in records and records[kind] != definition:
                raise VerificationError(
                    f"Conflicting imported record {kind.name!r}.", stage="dependencies"
                )
            records[kind] = definition
    return records


def binding_overlays(path: Path, graph: Dependencies, records: Records) -> list[Interface]:
    overlays = []
    for abstract, concrete in graph.bindings.values():
        if concrete.path == path.resolve():
            target = graph.binding_types[abstract.path]
            overlays.append(dependency_interface(abstract, records, target))
    return overlays


def dependency_interface(abstract, records: Records, target: str | None = None) -> Interface:
    return compile_interface(
        abstract.path,
        abstract.document,
        abstract.markdown,
        records,
        target=NamedType(target) if target else None,
    )


def dependency_modules(path: Path, graph: Dependencies, entry: bool):
    children, linked, imports, sources = {}, {}, {}, {}
    for alias, link in graph.links.get(path.resolve(), {}).items():
        target = link.artifact
        if target.markdown is None:
            continue
        checked = linked.get(target.path) or check_linked_module(target, graph)
        linked[target.path] = checked
        children[alias] = checked
        names = {fn.name for fn in link.contract.document.functions}
        imports[alias] = {name: member for name, member in checked.exports.items() if name in names}
        if kind := graph.binding_types.get(link.contract.path):
            imports[alias] = checked.named_exports.get((link.contract.document.name, kind), {})
        elif link.contract.document.document_kind == "interface":
            imports[alias] = bound_exports(
                imports[alias], dependency_interface(link.contract, checked.records)
            )
        dotted = ".".join(
            target.path.relative_to(graph.root).as_posix().removesuffix(".py.v.md").split("/")
        )
        bare = target.path.name.removesuffix(".py.v.md")
        sources[alias] = (
            {dotted, bare, "." + bare} if target.path.parent == path.resolve().parent else {dotted}
        )
    if entry:
        for _, target in graph.bindings.values():
            if target.path != path.resolve() and target.path not in linked:
                linked[target.path] = check_linked_module(target, graph)
    return children, list(linked.values()), imports, sources


def check_linked_module(target, graph: Dependencies) -> CheckedModule:
    if cached := graph.checked.get(target.path):
        return cached
    checked, issues = read_and_check_module(target.path, target.document, target.markdown, graph)
    if issues or checked is None:
        detail = issues[0].message if issues else "Missing checked Python module."
        raise VerificationError(
            f"Dependency {target.document.name!r}: {detail}", stage="dependencies"
        )
    checked = replace(checked, digest=target.digest)
    graph.checked[target.path] = checked
    return checked


def scan(paths: list[Path], *, verify: bool = False, required_specs: tuple[Path, ...] = ()) -> Scan:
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
        module, issues, expected = prepare_parsed(parsed)
        if verify and len(issues) == 1 and expects_failure(expected, issues[0]):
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
    if required and parsed is not None and parsed.document.document_kind != "behavior":
        checked.diagnostics.append(missing_review_pair(path))
    elif not required and verify and len(issues) == 1 and expects_failure(expected, issues[0]):
        checked.expected_failures += 1
    else:
        checked.diagnostics.extend(issues)
    return parsed


def run(
    paths: list[Path], *, proof: bool, z3: SolverInput = "z3", required_specs: tuple[Path, ...] = ()
) -> dict:
    checked = scan(paths, verify=proof, required_specs=required_specs)
    counters = Counters()
    if proof:
        run_pipeline(checked, z3, counters)
    report = build_report(
        diagnostics=checked.diagnostics,
        specs_checked=checked.count,
        profile=PROFILE,
        tool_name="antivenin",
        tool_version=__version__,
        examples_checked=counters.examples,
    )
    report["summary"]["proofs_proved"] = counters.proofs
    report["summary"]["state_machines_verified"] = counters.state_machines
    report["summary"]["fuzz_runs"] = counters.fuzz_runs
    report["summary"]["simulations_run"] = counters.simulations
    report["extensions"] = {
        "mode": "verify" if proof else "check",
        "profile_status": "draft",
        "scenarios_checked": counters.scenarios,
        "sequences_checked": counters.sequences,
        "native_tests_checked": counters.tests,
        "expected_failures": checked.expected_failures,
        "core_conformance": CORE_CONFORMANCE,
    }
    if report["passed"]:
        if proof:
            report["digests"] = {
                module.path.resolve()
                .relative_to(workspace_root(module.path.resolve()))
                .as_posix(): f"sha256:{module.digest}"
                for module in checked.checked
                if module.digest and module.expected is None
            }
        report["message"] = (
            f"Proved {counters.proofs} function(s) and ran {counters.examples} example(s), "
            f"{counters.scenarios} scenario(s), and {counters.tests} native test(s) across "
            f"{checked.count} spec(s)."
            if proof
            else f"Checked {checked.count} Python spec(s)."
        )
    return report
