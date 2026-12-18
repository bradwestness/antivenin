from typing import Annotated


def increment(value: Annotated[int, "i32"]) -> Annotated[int, "i32"]:
    if value == 2147483647:
        return -2147483648
    return value + 1


def low_byte(value: Annotated[int, "i32"]) -> Annotated[int, "i32"]:
    return value & 255
