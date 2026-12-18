"""Build canonical reports for full, structural, and proof-only verification."""

from typing import TYPE_CHECKING

from verifiedmark import build_report

from . import CORE_CONFORMANCE, PROFILE, __version__
from .manifests import workspace_root

if TYPE_CHECKING:
    from .verification import Counters, Scan


def verification_report(checked: "Scan", counters: "Counters", mode: str) -> dict:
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
        "mode": mode,
        "profile_status": "frozen",
        "scenarios_checked": counters.scenarios,
        "sequences_checked": counters.sequences,
        "native_tests_checked": counters.tests,
        "expected_failures": checked.expected_failures,
        "core_conformance": CORE_CONFORMANCE,
    }
    if report["passed"]:
        if mode == "verify":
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
            if mode == "verify"
            else f"Checked {checked.count} Python spec(s)."
        )
    if report["passed"] and mode == "prove":
        report["message"] = f"Proved {counters.proofs} selected or dependency function(s)."
    return report
