"""Price a trip by the number of zones it covers."""


def price(zones: int) -> int:
    return 250 + (zones - 1) * 125
