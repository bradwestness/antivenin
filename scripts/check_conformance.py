"""Check the pinned Core corpus and execute Python conformance fixtures."""

import argparse
import json
from pathlib import Path

from verifiedmark import __version__ as core_version
from verifiedmark import parse_document, validate_report

from antivenin import CORE_CONFORMANCE, PROFILE
from antivenin.verification import parse_spec_file, run

RELEASE = "0.2.4"


def check_core_corpus(root: Path) -> tuple[int, list[str]]:
    corpus = root / "conformance"
    errors = []
    count = 0
    for category, valid in (("valid", True), ("invalid", False)):
        cases = sorted((corpus / category).glob("*.v.md"))
        if not cases:
            errors.append(f"No Core fixtures in {category!r}.")
        for path in cases:
            count += 1
            document = parse_document(path.read_text(encoding="utf-8"), profile="core")
            parsed, diagnostics, _ = parse_spec_file(path)
            if document.passed != valid or (parsed is not None and not diagnostics) != valid:
                errors.append(f"Core structural verdict differed for {path.name}.")
    reports = sorted((corpus / "reports").glob("*.json"))
    if not reports:
        errors.append("No Core report fixtures found.")
    for path in reports:
        count += 1
        verdict = not validate_report(json.loads(path.read_text(encoding="utf-8")))
        if verdict != path.name.startswith("valid_"):
            errors.append(f"Report validation differed for {path.name}.")
    return count, errors


def check_python_vectors(root: Path, z3: str) -> tuple[int, list[str]]:
    manifest_path = root / "conformance/python-verdicts.json"
    if not manifest_path.is_file():
        return 0, []
    root = manifest_path.parent.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["profile"] != PROFILE:
        return 0, ["Python vectors target an unexpected profile version."]
    if manifest["core"] != "verifiedmark-core/0.2":
        return 0, ["Python vectors target an unexpected Core version."]
    errors = []
    for name, expected in manifest["fixtures"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            errors.append(f"Missing or unsafe Python vector {name!r}.")
            continue
        report = run([path], proof=True, z3=z3)
        if (
            validate_report(report)
            or report["passed"] != expected["passed"]
            or report["stage"] != expected["stage"]
        ):
            errors.append(f"Python verdict differed for {name}: {report['diagnostics']!r}")
    return len(manifest["fixtures"]), errors


def check_local_corpus(z3: str) -> tuple[int, list[str]]:
    directory = Path(__file__).resolve().parents[1] / "conformance"
    report = run([directory], proof=True, z3=z3)
    errors = list(validate_report(report))
    if report["extensions"]["core_conformance"] != CORE_CONFORMANCE:
        errors.append("Local report conformance status disagrees with the configured verifier.")
    if not report["passed"]:
        errors.extend(str(diagnostic) for diagnostic in report["diagnostics"])
    return report["summary"]["specs_checked"], errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verifiedmark", type=Path)
    parser.add_argument("--python-vectors", type=Path)
    parser.add_argument("--z3", default="z3")
    parser.add_argument(
        "--require-full",
        action="store_true",
        help="Fail unless full Core conformance is established.",
    )
    args = parser.parse_args()
    manifest = json.loads((args.verifiedmark / "versions.json").read_text(encoding="utf-8"))
    if manifest["release"] != RELEASE or core_version != RELEASE:
        parser.error(f"The Core corpus and the installed reference parser must both be {RELEASE}.")
    core, errors = check_core_corpus(args.verifiedmark)
    vectors_root = args.python_vectors or args.verifiedmark
    python, vector_errors = check_python_vectors(vectors_root, args.z3)
    errors.extend(vector_errors)
    local, local_errors = check_local_corpus(args.z3)
    errors.extend(local_errors)
    if args.python_vectors and not python:
        errors.append(f"No Python verdict manifest under {vectors_root}.")
    result = {
        "reference_release": RELEASE,
        "core_structural_cases_checked": core,
        "python_runtime_cases_checked": python,
        "antivenin_conformance_specs_checked": local,
        "fixture_errors": errors,
        "core_conformance": CORE_CONFORMANCE,
    }
    print(json.dumps(result, indent=2))
    return int(bool(errors or (args.require_full and CORE_CONFORMANCE != "complete")))


if __name__ == "__main__":
    raise SystemExit(main())
