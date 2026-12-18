"""Connect the Core parser, static checker, proof engine, and example runner."""

from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType, NoneType

from verifiedmark import Diagnostic, SpecDocument, SpecExpectFailure, build_report, parse_document

from . import PROFILE, __version__
from .constants import constants_for
from .document import MarkdownAdapter, adapt, functions_in
from .errors import VerificationError
from .examples import (
    Example,
    FixtureData,
    example_value,
    examples_for,
    matches_example,
    namespace_for,
)
from .fuzz import Fuzz, fuzz_for, run_fuzz
from .logic import Term, literal
from .manifests import MANIFEST, effective_document, validate_manifest
from .native import NativeTest, expects_failure, run_native
from .proof import Proof, build_proof, parameters, prove
from .refinement import (
    check_refinement_signatures,
    interface_methods,
    overlays_for,
    resolve_interfaces,
)
from .scenarios import Scenario, run_scenario, scenarios_for
from .signature import signature_of
from .simulation import Simulation, run_simulation, simulations_for
from .source import Body, Function, Helpers, parse_python
from .value_types import Port, report_inputs, report_value

SUFFIX = ".py.v.md"
IGNORED = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}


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


def discover(paths: list[Path]) -> tuple[list[Path], list[Diagnostic]]:
    found = set()
    diagnostics = []
    for path in paths:
        if path.is_dir():
            found.update(
                candidate
                for candidate in path.rglob(f"*{SUFFIX}")
                if not IGNORED.intersection(candidate.relative_to(path).parts)
                and candidate.is_file()
            )
        elif path.is_file() and path.name.endswith(SUFFIX):
            found.add(path)
        else:
            diagnostics.append(
                Diagnostic("tool", f"Expected a directory or a {SUFFIX} file.", spec=str(path))
            )
    if not found and not diagnostics:
        diagnostics.append(Diagnostic("tool", f"No *{SUFFIX} specifications found."))
    return sorted(found), diagnostics


def check_module(path: Path) -> tuple[CheckedModule | None, list[Diagnostic]]:
    checked, issues, _ = prepare(path)
    return checked, issues


def prepare(path: Path) -> tuple[CheckedModule | None, list[Diagnostic], SpecExpectFailure | None]:
    expected = None
    try:
        adapted, markdown = adapt(path.read_text(encoding="utf-8"))
        result = parse_document(adapted, spec_path=str(path))
        if result.spec is None:
            return None, result.diagnostics, None
        if result.spec.document_kind == "tests":
            expected = result.spec.expect_failure
        checked, issues = read_and_check_module(path, result.spec, markdown)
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
    path: Path, document: SpecDocument, markdown: MarkdownAdapter
) -> tuple[CheckedModule | None, list[Diagnostic]]:
    if path.name == MANIFEST:
        validate_manifest(path, document, markdown)
    document = effective_document(path, document)
    if path.name == MANIFEST:
        return CheckedModule(path, compile("", str(path), "exec"), {}, [], [], [], [], [], None), []
    if document.document_kind == "interface":
        interface_methods(path, document, markdown)
        return CheckedModule(path, compile("", str(path), "exec"), {}, [], [], [], [], [], None), []
    specs = functions_in(document, markdown)
    interfaces = resolve_interfaces(path, document)
    check_refinement_signatures(interfaces, specs)
    native = document.document_kind == "tests"
    constants = constants_for(document)
    prepared_examples = [
        example for spec in specs for example in examples_for(spec, FixtureData(path, constants))
    ]
    scenarios = [scenario for spec in specs for scenario in scenarios_for(spec)]
    fuzz = [plan for spec in specs for plan in fuzz_for(spec, constants)]
    simulations = [plan for spec in specs for plan in simulations_for(spec)]
    source = path.with_name(path.name.removesuffix(".v.md"))
    if not source.is_file():
        return None, [
            Diagnostic("export", "Missing paired Python module.", spec=str(path), file=str(source))
        ]
    try:
        functions, code = parse_python(source.read_bytes(), str(source))
    except VerificationError as error:
        return None, [error.diagnostic(path, file=source)]
    except OSError as error:
        return None, [
            Diagnostic("tool", f"Could not read module: {error}", spec=str(path), file=str(source))
        ]
    expected = {spec.function.name for spec in specs}
    exported = {name for name in functions if not name.startswith("_")}
    if expected != exported:
        details = (
            f"Missing {sorted(expected - exported)}; undeclared {sorted(exported - expected)}."
        )
        return None, [
            Diagnostic(
                "export",
                f"Module definitions differ from the spec. {details}",
                spec=str(path),
                file=str(source),
            )
        ]

    proofs, issues = check_functions(
        path, source, specs, functions, constants, interfaces, native=native
    )
    if issues:
        return None, issues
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
        code,
        proofs,
        prepared_examples,
        scenarios,
        fuzz,
        simulations,
        tests,
        document.expect_failure,
    ), []


def check_functions(path, source, specs, functions, constants, interfaces, *, native):
    try:
        helpers = check_helpers(functions)
    except VerificationError as error:
        return {}, [error.diagnostic(path, file=source)]

    proofs = {}
    for spec in specs:
        name = spec.function.name
        fn = functions[name]
        names = parameters(spec)
        try:
            if (signature := signature_of(fn)) != spec.signature:
                raise VerificationError(
                    f"Expected {spec.signature}, found {signature}.", stage="export", line=fn.lineno
                )
            paths = Body(Function(fn, signature), Helpers(helpers), (name,), native=native).lower(
                names
            )
        except VerificationError as error:
            return {}, [error.diagnostic(path, file=source, target=name)]
        if native or any(
            isinstance(param.annotation, Port) for param in signature.parameters.values()
        ):
            continue
        try:
            proofs[name] = build_proof(spec, names, paths, constants)
            proofs.update(overlays_for(interfaces, spec, paths, proofs[name]))
        except VerificationError as error:
            return {}, [error.diagnostic(path, target=name)]
    return proofs, []


def check_helpers(functions):
    helpers = {}
    for name, node in sorted(functions.items()):
        if name.startswith("_"):
            helper = Function(node, signature_of(node))
            if helper.ports:
                raise VerificationError(
                    "Private helpers cannot take capability ports.",
                    stage="capabilities",
                    line=node.lineno,
                )
            helpers[name] = helper
    for name, helper in helpers.items():
        names = {
            param.name: (
                literal(None)
                if param.annotation is NoneType
                else Term(param.annotation, f"private{index}")
            )
            for index, param in enumerate(helper.signature.parameters.values())
        }
        Body(helper, Helpers(helpers), (name,)).lower(names)
    return helpers


def scan(paths: list[Path], *, verify: bool = False) -> Scan:
    specs, diagnostics = discover(paths)
    checked = Scan(diagnostics=diagnostics, count=len(specs))
    for path in specs:
        module, issues, expected = prepare(path)
        if verify and len(issues) == 1 and expects_failure(expected, issues[0]):
            checked.expected_failures += 1
        else:
            checked.diagnostics.extend(issues)
        if module is not None:
            checked.checked.append(module)
    return checked


def run_examples(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.examples:
        return 0, None
    namespace = namespace_for(module.code)
    for count, example in enumerate(module.examples, 1):
        actual = example_value(namespace, example)
        if not matches_example(actual, example):
            return count, Diagnostic(
                "scenario",
                "Markdown example returned a different value.",
                spec=str(module.path),
                target=example.function,
                line=example.line,
                witness={
                    "kind": "example",
                    "seed": 0,
                    "inputs": report_inputs(example.inputs),
                    "expected": report_value(example.expected),
                    "actual": report_value(actual),
                },
            )
    return len(module.examples), None


def verify_module(module: CheckedModule, z3: str) -> tuple[int, Diagnostic | None]:
    for count, (name, proof) in enumerate(module.proofs.items()):
        try:
            if diagnostic := prove(proof, z3, str(module.path), name):
                return count, diagnostic
        except VerificationError as error:
            return count, error.diagnostic(module.path, target=name)
    return len(module.proofs), None


def run_scenarios(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.scenarios:
        return 0, None
    namespace = namespace_for(module.code)
    for count, scenario in enumerate(module.scenarios, 1):
        if diagnostic := run_scenario(namespace, scenario, str(module.path)):
            return count, diagnostic
    return len(module.scenarios), None


def run_tests(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.tests:
        return 0, None
    namespace = namespace_for(module.code)
    for count, test in enumerate(module.tests, 1):
        if diagnostic := run_native(namespace, test, str(module.path)):
            return count, diagnostic
    return len(module.tests), None


def run_fuzz_plans(module: CheckedModule, z3: str) -> tuple[int, Diagnostic | None]:
    if not module.fuzz:
        return 0, None
    total = 0
    namespace = namespace_for(module.code)
    for plan in module.fuzz:
        try:
            count, diagnostic = run_fuzz(plan, namespace, z3, str(module.path))
        except VerificationError as error:
            return total, error.diagnostic(module.path, target=plan.function)
        total += count
        if diagnostic is not None:
            return total, diagnostic
    return total, None


def run_simulations(module: CheckedModule) -> tuple[int, Diagnostic | None]:
    if not module.simulations:
        return 0, None
    total = 0
    namespace = namespace_for(module.code)
    for plan in module.simulations:
        count, issue = run_simulation(plan, namespace, str(module.path))
        total += count
        if issue is not None:
            return total, issue
    return total, None


def verification_steps(module: CheckedModule, z3: str, counters: Counters) -> Diagnostic | None:
    count, issue = verify_module(module, z3)
    counters.proofs += count
    if issue is not None:
        return issue
    count, issue = run_examples(module)
    counters.examples += count
    if issue is not None:
        return issue
    count, issue = run_scenarios(module)
    counters.scenarios += count
    if issue is not None:
        return issue
    count, issue = run_fuzz_plans(module, z3)
    counters.fuzz_runs += count
    if issue is not None:
        return issue
    count, issue = run_tests(module)
    counters.tests += count
    if issue is not None:
        return issue
    count, issue = run_simulations(module)
    counters.simulations += count
    return issue


def run(paths: list[Path], *, proof: bool, z3: str = "z3") -> dict:
    checked = scan(paths, verify=proof)
    counters = Counters()
    if proof:
        for module in checked.checked:
            issue = verification_steps(module, z3, counters)
            if issue is not None:
                if expects_failure(module.expected, issue):
                    checked.expected_failures += 1
                else:
                    checked.diagnostics.append(issue)
            elif module.expected is not None:
                checked.diagnostics.append(
                    Diagnostic(
                        "scenario",
                        f"Expected failure at {module.expected.stage!r}, but the test suite passed.",
                        spec=str(module.path),
                        witness={"kind": "scenario", "seed": 0},
                    )
                )
    report = build_report(
        diagnostics=checked.diagnostics,
        specs_checked=checked.count,
        profile=PROFILE,
        tool_name="antivenin",
        tool_version=__version__,
        examples_checked=counters.examples,
    )
    report["summary"]["proofs_proved"] = counters.proofs
    report["summary"]["fuzz_runs"] = counters.fuzz_runs
    report["summary"]["simulations_run"] = counters.simulations
    report["extensions"] = {
        "mode": "verify" if proof else "check",
        "profile_status": "draft",
        "scenarios_checked": counters.scenarios,
        "native_tests_checked": counters.tests,
        "expected_failures": checked.expected_failures,
        "core_conformance": "partial",
    }
    if report["passed"]:
        report["message"] = (
            f"Proved {counters.proofs} function(s) and ran {counters.examples} example(s), "
            f"{counters.scenarios} scenario(s), and {counters.tests} native test(s) across "
            f"{checked.count} spec(s)."
            if proof
            else f"Checked {checked.count} Python spec(s)."
        )
    return report
