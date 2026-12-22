"""Build canonical reports for full, structural, and proof-only verification."""

from pathlib import Path
from typing import TYPE_CHECKING

from verifiedmark import build_report

from . import CORE, CORE_CONFORMANCE, PROFILE, __version__
from .manifests import manifest_digests, workspace_root

if TYPE_CHECKING:
    from .dependencies import Dependencies
    from .verification import CheckedModule, Counters, Scan


def collect_checked_inputs(
    path: Path,
    source: Path | None,
    source_digest: str,
    graph: "Dependencies",
    linked: list["CheckedModule"],
) -> tuple[tuple[str, str], ...]:
    resolved = path.resolve()
    root = workspace_root(resolved)
    inputs: dict[str, str] = dict(manifest_digests(resolved))
    if source is not None and source_digest:
        inputs[source.resolve().relative_to(root).as_posix()] = f"sha256:{source_digest}"
    for dep_path, dep in graph.nodes.items():
        if dep_path != resolved and dep.digest:
            inputs[dep_path.relative_to(root).as_posix()] = f"sha256:{dep.digest}"
    for child in linked:
        if child.source_digest:
            child_src = child.path.resolve().with_name(child.path.name.removesuffix(".v.md"))
            inputs[child_src.relative_to(root).as_posix()] = f"sha256:{child.source_digest}"
    return tuple(sorted(inputs.items()))


def _evidence_entry(module: "CheckedModule", *, eligible: bool) -> dict:
    resolved = module.path.resolve()
    spec_rel = resolved.relative_to(workspace_root(resolved)).as_posix()
    policy: dict = {
        "permissions": module.effective_permissions.to_dict(),
        "overflow": module.effective_overflow,
    }
    if module.effective_limits:
        policy["limits"] = dict(module.effective_limits)
    return {
        "spec": spec_rel,
        "spec_digest": f"sha256:{module.digest}",
        "core": CORE,
        "profile": PROFILE,
        "effective_policy": policy,
        "checked_inputs": dict(module.checked_inputs),
        "eligible": eligible and module.document_kind == "behavior",
    }


def verification_report(checked: "Scan", counters: "Counters", mode: str) -> dict:
    unchecked = sum(module.unchecked_exports for module in checked.checked)
    report = build_report(
        diagnostics=checked.diagnostics,
        specs_checked=checked.count,
        profile=PROFILE,
        tool_name="antivenin",
        tool_version=__version__,
        examples_checked=counters.examples,
        unchecked_exports=unchecked,
    )
    report["summary"]["proofs_proved"] = counters.proofs
    report["summary"]["state_machines_verified"] = counters.state_machines
    report["summary"]["fuzz_runs"] = counters.fuzz_runs
    report["summary"]["simulations_run"] = counters.simulations
    if mode == "verify" and (counters.stub_total > 0 or report["passed"]):
        report["summary"]["stub_checks"] = {
            "count": counters.stub_passed,
            "total": counters.stub_total,
        }
    report["extensions"] = {
        "mode": mode,
        "profile_status": "frozen",
        "scenarios_checked": counters.scenarios,
        "sequences_checked": counters.sequences,
        "native_tests_checked": counters.tests,
        "expected_failures": checked.expected_failures,
        "core_conformance": CORE_CONFORMANCE,
    }
    if report["passed"]:
        subjects = [m for m in checked.checked if m.digest and m.expected is None]
        if mode == "verify":
            report["digests"] = {
                module.path.resolve()
                .relative_to(workspace_root(module.path.resolve()))
                .as_posix(): f"sha256:{module.digest}"
                for module in subjects
            }
        if subjects:
            report["evidence"] = [
                _evidence_entry(module, eligible=mode == "verify") for module in subjects
            ]
        report["message"] = (
            f"Proved {counters.proofs} function(s) and ran {counters.examples} example(s), "
            f"{counters.scenarios} scenario(s), and {counters.tests} native test(s) across "
            f"{checked.count} spec(s)."
            if mode == "verify"
            else f"Checked {checked.count} Python spec(s)."
        )
    if report["passed"] and mode == "prove":
        report["message"] = f"Proved {counters.proofs} selected or dependency function(s)."
    return report
