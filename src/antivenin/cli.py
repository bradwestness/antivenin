"""Console entry point shared with python -m antivenin."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .verification import run


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="antivenin", description="VerifiedMark for Python")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, help_text in [
        ("check", "Check syntax, signatures, and the supported Python subset."),
        ("verify", "Prove contracts with Z3 and run the Markdown examples."),
    ]:
        target = commands.add_parser(command, help=help_text)
        target.add_argument("paths", nargs="*", type=Path, default=[Path(".")])
        target.add_argument(
            "--json", action="store_true", help="Emit a verifiedmark-report/0.2 report."
        )
        if command == "verify":
            target.add_argument("--z3", default=os.environ.get("ANTIVENIN_Z3", "z3"))
    args = parser.parse_args(argv)
    report = run(args.paths, proof=args.command == "verify", z3=getattr(args, "z3", "z3"))
    if args.json:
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
    return 0 if report["passed"] else 1
