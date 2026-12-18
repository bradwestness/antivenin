from __future__ import annotations

MAX_COUNT = 10


def limit() -> int:
    return MAX_COUNT


def value(value: int) -> int:
    return value + MAX_COUNT


def decode(payload: bytes) -> int:
    return int.from_bytes(payload, "big")


def decode_signed(payload: bytes) -> int:
    return int.from_bytes(payload, "little", signed=True)
