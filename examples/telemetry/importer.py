"""Stream length-prefixed records and deduplicate successfully decoded readings."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import BinaryIO, Literal

from .frame import Reading, decode_frame


@dataclass(frozen=True)
class Issue:
    offset: int
    kind: Literal["duplicate", "malformed"]
    reason: str


@dataclass(frozen=True)
class ImportSummary:
    accepted: int
    duplicates: int
    malformed: int


def import_batch(
    source: BinaryIO,
    *,
    accept: Callable[[Reading], None],
    report_issue: Callable[[Issue], None],
) -> ImportSummary:
    """Import a blocking binary stream, keeping the first valid reading for each key."""
    accepted = duplicates = malformed = 0
    seen: set[tuple[int, int]] = set()
    for offset, frame in _records(source):
        if frame is None:
            malformed += 1
            report_issue(Issue(offset, "malformed", "truncated record"))
            continue
        reading = decode_frame(frame)
        if reading is None:
            malformed += 1
            report_issue(Issue(offset, "malformed", "invalid telemetry frame"))
            continue
        key = reading.sensor_id, reading.sequence
        if key in seen:
            duplicates += 1
            report_issue(Issue(offset, "duplicate", f"sensor {key[0]} sequence {key[1]}"))
            continue
        seen.add(key)
        accept(reading)
        accepted += 1
    return ImportSummary(accepted, duplicates, malformed)


def _records(source: BinaryIO) -> Iterator[tuple[int, bytes | None]]:
    offset = 0
    while prefix := source.read(1):
        size = prefix[0]
        frame = _read_frame(source, size)
        yield offset, frame
        if frame is None:
            return
        offset += 1 + size


def _read_frame(source: BinaryIO, size: int) -> bytes | None:
    frame = bytearray()
    while len(frame) < size:
        chunk = source.read(size - len(frame))
        if not chunk:
            return None
        frame.extend(chunk)
    return bytes(frame)
