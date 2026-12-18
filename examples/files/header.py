"""Probe a packet's fixed prefix."""


def has_header(payload: bytes, *, prefix: bytes = b"VM") -> bool:
    return payload.startswith(prefix)
