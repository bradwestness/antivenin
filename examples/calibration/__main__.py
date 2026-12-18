"""Read calibration input as CSV and emit one JSON object per accepted row."""

import argparse
import csv
import json
import sys
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path

from .policy import classify, normalize


@dataclass(frozen=True)
class Calibration:
    offset: float
    lower: float
    upper: float


def load_settings(path: Path) -> dict[str, Calibration]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not document:
        raise ValueError("settings must map channel names to calibration settings")
    return {channel: parse_settings(channel, entry) for channel, entry in document.items()}


def parse_settings(channel: str, entry: object) -> Calibration:
    if not channel or channel != channel.strip():
        raise ValueError("settings channel names must be nonempty and trimmed")
    if not isinstance(entry, dict) or set(entry) != {"offset", "lower", "upper"}:
        raise ValueError(f"{channel}: expected offset, lower, and upper")
    offset, lower, upper = (entry[field] for field in ("offset", "lower", "upper"))
    if any(type(value) not in (int, float) for value in (offset, lower, upper)):
        raise ValueError(f"{channel}: settings must be numbers")
    if not -10.0 <= offset <= 10.0 or not -510.0 <= lower <= upper <= 510.0:
        raise ValueError(
            f"{channel}: require -10 <= offset <= 10 and -510 <= lower <= upper <= 510"
        )
    return Calibration(float(offset), float(lower), float(upper))


def calibrate_row(row: list[str], settings: dict[str, Calibration]) -> dict:
    if len(row) != 2 or not row[0].strip():
        raise ValueError("expected a channel and a raw reading")
    channel, raw = (cell.strip() for cell in row)
    if channel not in settings:
        raise ValueError(f"unknown channel {channel!r}")
    calibration = settings[channel]
    value = None
    if raw:
        reading = float(raw)
        if not -1000.0 <= reading <= 1000.0:
            raise ValueError("raw reading must be finite and within [-1000, 1000]")
        value = normalize(reading, offset=calibration.offset)
    status = classify(value, calibration.lower, calibration.upper)
    return {"channel": channel, "value": value, "status": status}


def process(rows, settings: dict[str, Calibration]) -> bool:
    if next(rows, None) != ["channel", "raw"]:
        raise ValueError("expected CSV header channel,raw")
    failed = False
    for row in rows:
        try:
            result = calibrate_row(row, settings)
        except ValueError as error:
            print(f"calibration: line {rows.line_num}: {error}", file=sys.stderr)
            failed = True
        else:
            print(json.dumps(result, allow_nan=False))
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate readings from a CSV file.")
    parser.add_argument("input", help="CSV file or - for stdin")
    parser.add_argument("--settings", type=Path, required=True, help="JSON calibration settings")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.settings)
        source = (
            nullcontext(sys.stdin)
            if args.input == "-"
            else Path(args.input).open(encoding="utf-8", newline="")
        )
        with source as stream:
            rows = csv.reader(stream, strict=True)
            failed = process(rows, settings)
        sys.stdout.flush()
        return int(failed)
    except BrokenPipeError:
        with suppress(OSError):
            sys.stdout.close()
        return 2
    except (OSError, ValueError, csv.Error) as error:
        print(f"calibration: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
