"""Produce a daily statement of capped fares from a CSV batch of trips."""

import argparse
import csv
import json
import sys
from contextlib import nullcontext, suppress
from pathlib import Path

from .fare import add_trip


def parse_trip(row: list[str]) -> tuple[str, int]:
    if len(row) != 2 or not row[0].strip():
        raise ValueError("expected a rider ID and a zone count")
    rider, raw_zones = row
    zones = int(raw_zones)
    if not 1 <= zones <= 3:
        raise ValueError("zone count must be 1, 2, or 3")
    return rider.strip(), zones


def daily_fares(rows, *, cap: int | None) -> dict[str, int]:
    if next(rows, None) != ["rider", "zones"]:
        raise ValueError("expected CSV header rider,zones")
    totals: dict[str, int] = {}
    for row in rows:
        try:
            rider, zones = parse_trip(row)
        except ValueError as error:
            raise ValueError(f"line {rows.line_num}: {error}") from error
        spent = totals.get(rider, 0)
        totals[rider] = add_trip(spent, zones) if cap is None else add_trip(spent, zones, cap=cap)
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calculate a day's capped transit fares.")
    parser.add_argument("input", help="CSV file or - for stdin")
    parser.add_argument("--cap", type=int, help="daily cap in cents (default: 650)")
    args = parser.parse_args(argv)
    if args.cap is not None and not 0 <= args.cap <= 10000:
        parser.error("--cap must be within [0, 10000] cents")
    try:
        source = (
            nullcontext(sys.stdin)
            if args.input == "-"
            else Path(args.input).open(encoding="utf-8", newline="")
        )
        with source as stream:
            totals = daily_fares(csv.reader(stream, strict=True), cap=args.cap)
        for rider, total in sorted(totals.items()):
            print(json.dumps({"rider": rider, "total_cents": total}))
        sys.stdout.flush()
    except BrokenPipeError:
        with suppress(OSError):
            sys.stdout.close()
        return 2
    except (OSError, ValueError, csv.Error) as error:
        print(f"transit fares: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
