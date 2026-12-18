"""Import a binary file or standard input and emit JSON Lines."""

import argparse
import json
import sys
from contextlib import nullcontext, suppress
from dataclasses import asdict
from pathlib import Path

from .importer import import_batch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a batch of binary telemetry readings.")
    parser.add_argument("input", help="path to a binary batch, or - to read standard input")
    args = parser.parse_args(argv)

    try:
        stream = nullcontext(sys.stdin.buffer) if args.input == "-" else Path(args.input).open("rb")
        with stream as source:
            summary = import_batch(
                source,
                accept=lambda reading: print(json.dumps(asdict(reading))),
                report_issue=lambda issue: print(json.dumps(asdict(issue)), file=sys.stderr),
            )
        sys.stdout.flush()
    except OSError as error:
        try:
            sys.stdout.flush()
        except OSError:
            with suppress(OSError):
                sys.stdout.close()
        print(f"telemetry: {error}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(summary)), file=sys.stderr)
    return int(summary.malformed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
