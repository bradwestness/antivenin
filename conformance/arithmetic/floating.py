def half(value: float) -> float:
    return value / 2.0


def sorts_after_zero(value: float) -> bool:
    return value > 0.0


def beyond_integer(value: float, threshold: int) -> bool:
    return value > threshold


def remainder(value: float, divisor: float) -> float:
    return value % divisor


def nan_value() -> float:
    positive = 1e400
    return positive - positive
