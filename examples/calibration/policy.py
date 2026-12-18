"""Calibrate optional binary64 readings and classify the result."""


def normalize(raw: float, *, offset: float = 0.0) -> float:
    return raw / 2.0 + offset


def classify(value: float | None, lower: float, upper: float) -> str:
    if value is None:
        return "missing"
    if value < lower:
        return "low"
    if value > upper:
        return "high"
    return "ok"
