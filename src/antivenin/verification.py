"""Connect the Core parser, static checker, proof engine, and example runner."""

from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType

from verifiedmark import Diagnostic, build_report, parse_document

from . import PROFILE, __version__
from .document import adapt, functions_in
from .errors import VerificationError
from .examples import Example, example_value, examples_for, matches_example, namespace_for
from .proof import Proof, build_proof, parameters, prove
from .signature import signature_of
from .source import Body, parse_python

SUFFIX = ".py.v.md"
IGNORED = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist"}


@dataclass(frozen=True)
class CheckedModule:
    path: Path
    code: CodeType
    proofs: dict[str, Proof]
    examples: list[Example]


@dataclass
class Scan:
    checked: list[CheckedModule] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    count: int = 0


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
    try:
        return read_and_check_module(path)
    except VerificationError as error:
        return None, [error.diagnostic(path)]
    except (OSError, UnicodeError) as error:
        return None, [Diagnostic("tool", f"Could not read specification: {error}", spec=str(path))]
    except RecursionError:
        return None, [
            Diagnostic("check", "Source or specification nests too deeply.", spec=str(path))
        ]


def read_and_check_module(path: Path) -> tuple[CheckedModule | None, list[Diagnostic]]:
    adapted, markdown = adapt(path.read_text(encoding="utf-8"))
    result = parse_document(adapted, spec_path=str(path))
    if result.spec is None:
        return None, result.diagnostics
    specs = functions_in(result.spec, markdown)
    prepared_examples = [example for spec in specs for example in examples_for(spec)]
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
    if expected != set(functions):
        details = f"Missing {sorted(expected - functions.keys())}; undeclared {sorted(functions.keys() - expected)}."
        return None, [
            Diagnostic(
                "export",
                f"Module definitions differ from the spec. {details}",
                spec=str(path),
                file=str(source),
            )
        ]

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
            paths = Body(spec.signature.return_annotation).lower(fn, names)
        except VerificationError as error:
            return None, [error.diagnostic(path, file=source, target=name)]
        try:
            proofs[name] = build_proof(spec, names, paths)
        except VerificationError as error:
            return None, [error.diagnostic(path, target=name)]
    return CheckedModule(path, code, proofs, prepared_examples), []


def scan(paths: list[Path]) -> Scan:
    specs, diagnostics = discover(paths)
    checked = Scan(diagnostics=diagnostics, count=len(specs))
    for path in specs:
        module, issues = check_module(path)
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
                    "inputs": example.inputs,
                    "expected": example.expected,
                    "actual": actual,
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


def run(paths: list[Path], *, proof: bool, z3: str = "z3") -> dict:
    checked = scan(paths)
    proofs = 0
    examples = 0
    if proof:
        for module in checked.checked:
            count, issue = verify_module(module, z3)
            proofs += count
            if issue is None:
                count, issue = run_examples(module)
                examples += count
            if issue is not None:
                checked.diagnostics.append(issue)
    report = build_report(
        diagnostics=checked.diagnostics,
        specs_checked=checked.count,
        profile=PROFILE,
        tool_name="antivenin",
        tool_version=__version__,
        examples_checked=examples,
    )
    report["summary"]["proofs_proved"] = proofs
    report["extensions"] = {"mode": "verify" if proof else "check", "profile_status": "draft"}
    if report["passed"]:
        report["message"] = (
            f"Verified {proofs} function(s) and ran {examples} example(s) across {checked.count} spec(s)."
            if proof
            else f"Checked {checked.count} Python spec(s)."
        )
    return report
