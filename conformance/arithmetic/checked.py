from typing import Annotated


def increment(value: Annotated[int, "i32"]) -> Annotated[int, "i32"]:
    return value + 1


def divide(value: Annotated[int, "i64"], divisor: Annotated[int, "i64"]) -> Annotated[int, "i64"]:
    return value // divisor
