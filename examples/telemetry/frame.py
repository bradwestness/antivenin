"""Decode an individual telemetry frame without I/O."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Reading:
    sensor_id: int
    sequence: int
    milliunits: int


def decode_frame(frame: bytes, /) -> Reading | None:
    if len(frame) != 8 or not frame.startswith(b"TM") or frame[2] != 5:
        return None

    sensor_id = frame[3]
    sequence = 256 * frame[4] + frame[5]
    signed_high = frame[6]
    if signed_high >= 128:
        signed_high = signed_high - 256
    milliunits = 256 * signed_high + frame[7]
    return Reading(sensor_id, sequence, milliunits)
