"""Console entry point shared with python -m antivenin."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .editor_server import serve_editor
from .metrics import Metrics
from .oracle import serve
from .review import collapsed_specs, git_root, initialize
from .solver import DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS, Solver
from .solver_check import solver_version
from .verification import run


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="antivenin", description="VerifiedMark for Python")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    z3_default = os.environ.get("ANTIVENIN_Z3", "z3")
    doctor = commands.add_parser("doctor", help="Report the Z3 executable and version.")
    doctor.add_argument("--z3", default=z3_default)
    init = commands.add_parser("init", help="Configure spec-first review in a Git workspace.")
    init.add_argument("--vscode", action="store_true", help="Enable VS Code Explorer file nesting.")
    init.add_argument(
        "--collapse-verified",
        nargs="+",
        type=Path,
        default=[],
        metavar="IMPLEMENTATION",
        help="Collapse the selected paired Python implementations in GitHub diffs.",
    )
    for command, help_text in [
        ("check", "Check syntax, signatures, and the supported Python subset."),
        ("verify", "Prove contracts with Z3 and run the Markdown examples."),
    ]:
        target = commands.add_parser(command, help=help_text)
        target.add_argument("paths", nargs="*", type=Path, default=[Path(".")])
        target.add_argument(
            "--json", action="store_true", help="Emit a verifiedmark-report/0.3 report."
        )
        target.add_argument(
            "--attestations",
            type=Path,
            default=None,
            metavar="FILE",
            help="Orchestrator receipt bundle JSON for foreign specification imports.",
        )
        if command == "verify":
            target.add_argument("--z3", default=z3_default)
            target.add_argument(
                "--coverage", action="store_true", help="Measure checked branch coverage."
            )
            target.add_argument(
                "--min-coverage",
                type=_percentage,
                default=None,
                metavar="PCT",
                help="Enforce a minimum checked branch coverage percentage (0-100).",
            )
            target.add_argument(
                "--mutation",
                action="store_true",
                help="Measure deterministic mutation completeness.",
            )
            target.add_argument(
                "--min-mutation",
                type=_percentage,
                default=None,
                metavar="PCT",
                help="Enforce a minimum mutation completeness percentage (0-100).",
            )
            target.add_argument(
                "--cache-dir", type=Path, help="Reuse proofs in a trusted local cache directory."
            )
            target.add_argument(
                "--timeout-ms",
                type=_solver_timeout,
                default=DEFAULT_TIMEOUT_MS,
                help="Z3 time budget per query in milliseconds (default: %(default)s).",
            )
            target.add_argument(
                "--check-pairs",
                action="store_true",
                help="Also verify every Git-collapsed Python implementation.",
            )
    for command, description in (
        ("mcp", "Serve read-only VerifiedMark Oracle tools over MCP stdio."),
        ("lsp", "Serve diagnostics and contract previews over Language Server Protocol."),
    ):
        endpoint = commands.add_parser(command, help=description)
        endpoint.add_argument("--z3", default=z3_default)
        endpoint.add_argument("--timeout-ms", type=_solver_timeout, default=DEFAULT_TIMEOUT_MS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command in {"mcp", "lsp"}:
        return _serve(args)
    if args.command == "doctor":
        return _doctor(args.z3)
    try:
        if args.command == "init":
            if not args.vscode and not args.collapse_verified:
                parser.error("select --vscode, --collapse-verified, or both")
            initialize(git_root(), vscode=args.vscode, collapse=args.collapse_verified)
            return 0
        required = tuple(collapsed_specs(git_root())) if getattr(args, "check_pairs", False) else ()
    except (OSError, ValueError) as error:
        parser.error(str(error))
    proof = args.command == "verify"
    report = run(
        args.paths,
        proof=proof,
        z3=_verification_solver(args) if proof else "z3",
        required_specs=required,
        metrics=_metrics(args) if proof else None,
        attestations=args.attestations,
    )
    _print_report(report, json_output=args.json)
    return 0 if report["passed"] else 1


def _serve(args: argparse.Namespace) -> int:
    solver = Solver(args.z3, args.timeout_ms)
    if args.command == "mcp":
        serve(sys.stdin, sys.stdout, z3=solver)
        return 0
    try:
        return serve_editor(sys.stdin.buffer, sys.stdout.buffer, z3=solver)
    except (OSError, ValueError) as error:
        print(f"antivenin: {error}", file=sys.stderr)
        return 1


def _metrics(args: argparse.Namespace) -> Metrics | None:
    coverage = args.coverage or args.min_coverage is not None
    mutation = args.mutation or args.min_mutation is not None
    if not coverage and not mutation:
        return None
    return Metrics(
        coverage=coverage,
        mutation=mutation,
        min_coverage=args.min_coverage,
        min_mutation=args.min_mutation,
    )


def _percentage(raw: str) -> int:
    value = int(raw)
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("Percentage must be from 0 to 100.")
    return value


def _verification_solver(args: argparse.Namespace) -> Solver:
    solver = Solver(args.z3, args.timeout_ms)
    return solver if args.cache_dir is None else solver.with_cache(args.cache_dir)


def _solver_timeout(raw: str) -> int:
    value = int(raw)
    if not 1 <= value <= MAX_TIMEOUT_MS:
        raise argparse.ArgumentTypeError(f"Timeout must be from 1 to {MAX_TIMEOUT_MS} ms.")
    return value


def _doctor(z3: str) -> int:
    try:
        path, version = solver_version(z3)
    except (OSError, ValueError) as error:
        print(f"antivenin: {error}", file=sys.stderr)
        return 1
    print(f"{path}\n{version}")
    return 0


def _print_report(report: dict, *, json_output: bool) -> None:
    if json_output:
        print(json.dumps(report, indent=2))
    elif report["passed"]:
        print(report["message"])
    else:
        for diagnostic in report["diagnostics"]:
            location = diagnostic.get("file", diagnostic.get("spec", "antivenin"))
            if "line" in diagnostic:
                location = f"{location}:{diagnostic['line']}"
            print(f"{location}: [{diagnostic['stage']}] {diagnostic['message']}", file=sys.stderr)
            if "witness" in diagnostic:
                print(f"  {json.dumps(diagnostic['witness'], sort_keys=True)}", file=sys.stderr)
